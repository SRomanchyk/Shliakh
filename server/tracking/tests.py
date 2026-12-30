import datetime
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from trips.models import Trip

from .models import Position, ShareLink
from points.models import Route

from .services import distance_km, estimate_eta, public_snapshot, record_position, remaining_km, remaining_road_km


class TrackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=StringIO())

    def test_distance(self):
        # Київ — Полтава по прямій ≈ 300 км
        self.assertAlmostEqual(distance_km(50.45, 30.52, 49.59, 34.55), 300, delta=10)

    def test_demo_positions_and_eta(self):
        trip = Trip.objects.get(tractor__plate="BH2731EK", status="in_transit")
        self.assertGreater(trip.positions.count(), 5)
        last = trip.positions.order_by("-at").first()
        eta = estimate_eta(trip, last)
        self.assertGreater(eta, last.at)
        trip.refresh_from_db()
        self.assertEqual(trip.eta_unloading_at, eta)

    def test_no_positions_outside_trip(self):
        planned = Trip.objects.filter(status="planned").first()
        with self.assertRaises(ValidationError):
            record_position(planned, Decimal("49.6"), Decimal("34.5"))
        delivered = Trip.objects.filter(status="delivered").first()
        with self.assertRaises(ValidationError):
            record_position(delivered, Decimal("49.6"), Decimal("34.5"))

    def test_public_data_shows_truck_only_during_trip(self):
        link = ShareLink.objects.get(trip__tractor__plate="BH2731EK", trip__status="in_transit")
        r = self.client.get(f"/api/tracking/{link.token}/")  # без входу
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r["Cache-Control"])
        data = r.json()
        self.assertEqual(data["ttn"], link.trip.ttn_number)
        self.assertTrue(data["visible"])
        self.assertTrue(data["track"])
        self.assertIsNotNone(data["eta"])
        self.assertEqual(data["tractor"], "BH2731EK")

        # Після вивантаження карта ховається
        trip = link.trip
        Trip.objects.filter(pk=trip.pk).update(status="delivered", delivered_at=timezone.now())
        data = self.client.get(f"/api/tracking/{link.token}/").json()
        self.assertFalse(data["visible"])
        self.assertEqual(data["track"], [])
        self.assertIsNone(data["remaining_km"])
        trip.refresh_from_db()
        self.assertFalse(public_snapshot(trip)["visible"])

    def test_public_data_has_no_prices_or_driver(self):
        link = ShareLink.objects.get(trip__tractor__plate="BH2731EK", trip__status="in_transit")
        trip = link.trip
        data = self.client.get(f"/api/tracking/{link.token}/").json()
        self.assertEqual(set(data), {
            "ttn", "status", "status_label", "visible", "cargo", "carrier", "tractor", "trailer",
            "from", "to", "track", "eta", "remaining_km", "events", "incident_since",
        })
        text = str(data)
        self.assertNotIn("+380", text)  # телефонів немає
        self.assertNotIn(trip.driver.last_name, text)  # ПІБ водія немає
        self.assertNotIn("rate", text)

    def test_public_events_hide_free_text(self):
        """Аудит безпеки: причина затримки, опис інциденту, примітки й фото — не для сторонніх за посиланням."""
        from trips.models import TripEvent
        link = ShareLink.objects.get(trip__tractor__plate="BH2731EK", trip__status="in_transit")
        trip = link.trip
        now = timezone.now()
        TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.DELAY, at=now, delay_min=30,
                                 note="Іваненко, тел. 067 111 22 33, чекаю шиномонтаж")
        TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.ACCIDENT, at=now, note="Постраждалий водій Петренко")
        TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=now, note="Внутрішня примітка диспетчера")
        texts = [e["text"] for e in self.client.get(f"/api/tracking/{link.token}/").json()["events"]]
        joined = " ".join(texts)
        for secret in ("Іваненко", "067", "Петренко", "Внутрішня"):
            self.assertNotIn(secret, joined)
        self.assertIn("Затримка ≈30 хв", texts)
        self.assertIn(TripEvent.Kind.ACCIDENT.label, texts)

    def test_old_server_address_redirects_to_cabinet_page(self):
        link = ShareLink.objects.get(trip__tractor__plate="BH2731EK", trip__status="in_transit")
        with self.settings(SITE_URL="https://shliakh.example/"):
            r = self.client.get(link.path)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], f"https://shliakh.example/t/{link.token}")

    def test_demo_reload_twice(self):
        call_command("load_demo_tracking", stdout=StringIO())  # друге завантаження поверх перших даних
        self.assertEqual(Trip.objects.filter(allocation__order__number=1042).count(), 12)
        self.assertEqual(ShareLink.objects.count(), 4)

    def test_unknown_token_404(self):
        self.assertEqual(self.client.get("/t/nonexistent/").status_code, 404)
        self.assertEqual(self.client.get("/api/tracking/nonexistent/").status_code, 404)

    def test_admin_map_and_pages(self):
        admin = get_user_model().objects.create_superuser("admin@test.example", "s3cret-pass")
        self.client.force_login(admin)
        page = self.client.get("/admin/tracking/sharelink/map/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("BH2731EK", page.content.decode())
        trip = Trip.objects.get(tractor__plate="BH2731EK", status="in_transit")
        page = self.client.get(f"/admin/trips/trip/{trip.pk}/change/").content.decode()
        self.assertIn("ETA", page)
        for url in ["/admin/tracking/position/", "/admin/tracking/sharelink/", "/admin/trips/trip/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_positions_ordered_in_time(self):
        trip = Trip.objects.get(tractor__plate="BH6604EM", status="in_transit")
        times = list(trip.positions.values_list("at", flat=True))
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(isinstance(t, datetime.datetime) for t in times))
        self.assertEqual(Position.objects.filter(source="demo").count(), Position.objects.count())


class RoadRemainingTests(TestCase):
    """Залишок шляху вздовж маршруту дорогами (рішення 30.12.2026), без маршруту — по прямій × коефіцієнт."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=StringIO())

    def test_remaining_along_path(self):
        path = [[50.0, 30.0], [50.0, 31.0], [49.0, 31.0]]  # гак: на схід, потім на південь
        full = distance_km(50, 30, 50, 31) + distance_km(50, 31, 49, 31)
        self.assertAlmostEqual(remaining_road_km(path, 50.0, 30.0), full, delta=0.5)
        # машина на повороті — лишилась тільки ділянка на південь
        self.assertAlmostEqual(remaining_road_km(path, 50.0, 31.0), distance_km(50, 31, 49, 31), delta=0.5)

    def test_trip_uses_saved_road_route(self):
        trip = Trip.objects.get(tractor__plate="BH2731EK", status="in_transit")
        straight = remaining_km(trip)
        lp, up = trip.cur_loading_point, trip.cur_unloading_point
        pos = trip.positions.order_by("-at").first()
        # маршрут дорогами — довгий гак через машину: залишок рахується вздовж нього
        path = [[float(lp.lat), float(lp.lng)], [float(pos.lat), float(pos.lng)],
                [float(pos.lat) + 2, float(pos.lng)], [float(up.lat), float(up.lng)]]
        Route.objects.create(from_point=lp, to_point=up, from_lat=lp.lat, from_lng=lp.lng, to_lat=up.lat,
                             to_lng=up.lng, km=999, path=path, provider="test")
        self.assertGreater(remaining_km(trip), straight + 100)
        self.client.force_login(get_user_model().objects.get(email="logist@agro-shid.example"))
        route = self.client.get(f"/api/trips/{trip.pk}/").json()["route"]
        self.assertEqual(route["distance_km"], 999)
        self.assertEqual(len(route["road_path"]), 4)
