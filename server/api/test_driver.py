"""Мобільна сторінка водія: доступ лише за чинним посиланням і лише до своїх рейсів."""

import datetime
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api.driver_views import client_time
from audit.models import AuditEntry
from companies.models import Membership
from fleet.models import Driver, DriverAccess
from tracking.models import Position
from trips.models import Trip, TripEvent

ZL = "dispatch@zernolog.example"
DK = "dispatch@dnipro-cargo.example"
TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-media-")

# 1×1 піксель PNG
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class DriverTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.filter(allocation__carrier__code="99000109", status=Trip.Status.PLANNED).first()
        cls.driver = cls.trip.driver
        cls.other_trip = Trip.objects.exclude(driver=cls.driver).filter(status=Trip.Status.PLANNED).first()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def invite(self, driver=None, email=ZL):
        self.client.force_login(get_user_model().objects.get(email=email))
        r = self.client.post(reverse("api:driver-invite", args=[(driver or self.driver).id]))
        self.client.logout()
        return r

    def token(self):
        r = self.invite()
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["path"].removeprefix("/d/")

    def home(self, token):
        return self.client.get(reverse("api:driver-home", args=[token]))

    def step(self, token, step, data=None, trip=None, **kw):
        return self.client.post(
            reverse("api:driver-step", args=[token, (trip or self.trip).id, step]), data or {}, **kw
        )



class DriverAppTests(DriverTestBase):
    def test_only_own_carrier_can_invite(self):
        self.assertEqual(self.invite(email=DK).status_code, 404)

    def test_token_is_stored_only_as_hash(self):
        token = self.token()
        acc = DriverAccess.objects.get(driver=self.driver)
        self.assertNotEqual(acc.token_hash, token)
        self.assertEqual(acc.token_hash, DriverAccess.hash(token))

    def test_home_lists_only_own_trips(self):
        token = self.token()
        data = self.home(token).json()
        self.assertEqual(data["driver"]["name"], self.driver.full_name)
        own = set(Trip.objects.filter(driver=self.driver, status__in=["planned", "loading", "in_transit", "unloading"])
                  .values_list("id", flat=True))
        self.assertEqual({t["id"] for t in data["trips"]}, own)
        self.assertNotIn("phone", str(data["trips"][0]["from"]).lower().replace("contact_phone", ""))

    def test_bad_revoked_and_replaced_links(self):
        self.assertEqual(self.home("not-a-real-token").status_code, 404)
        old = self.token()
        new = self.token()  # нове посилання скасовує старе
        self.assertEqual(self.home(old).status_code, 404)
        self.assertEqual(self.home(new).status_code, 200)
        self.client.force_login(get_user_model().objects.get(email=ZL))
        self.client.post(reverse("api:driver-revoke", args=[self.driver.id]))
        self.client.logout()
        self.assertEqual(self.home(new).status_code, 404)

    def test_reinvite_after_revoke_is_active_with_new_date(self):
        """Повторне запрошення після відкликання: доступ знову діє, дата — нового посилання."""
        self.token()
        DriverAccess.objects.filter(driver=self.driver).update(
            is_active=False, created_at=timezone.now() - datetime.timedelta(days=10))
        self.client.force_login(get_user_model().objects.get(email=ZL))
        r = self.client.post(reverse("api:driver-invite", args=[self.driver.id]))
        self.assertEqual(r.status_code, 200, r.content)
        acc = next(d for d in self.client.get(reverse("api:driver-list")).json()
                   if d["id"] == self.driver.id)["app_access"]
        self.assertTrue(acc["active"])
        self.assertEqual(acc["created_at"][:10], timezone.localdate().isoformat())

    def test_inactive_driver_loses_access(self):
        token = self.token()
        Driver.objects.filter(pk=self.driver.pk).update(is_active=False)
        self.assertEqual(self.home(token).status_code, 404)

    def test_full_trip_from_phone(self):
        token = self.token()
        j = {"content_type": "application/json"}
        self.assertEqual(self.step(token, "load", {"weight": "25"}, **j).status_code, 400)  # спершу «Я на місці»
        self.assertEqual(self.step(token, "arrive_loading").json()["status"], "loading")
        self.assertEqual(self.step(token, "load", {"weight": "abc"}, **j).status_code, 400)
        r = self.step(token, "load", {"weight": "24,9", "ticket": "T-77"}, **j)
        self.assertEqual(r.json()["status"], "in_transit", r.content)
        self.assertEqual(r.json()["loaded_t"], 24.9)
        lp = self.trip.order.loading_point
        r = self.step(token, "position", {"lat": float(lp.lat) - 0.3, "lng": float(lp.lng) - 0.3, "speed_kmh": 71.6}, **j)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.step(token, "delay", {"minutes": 40, "reason": "Черга на заправці"}, **j).status_code, 200)
        self.assertEqual(self.step(token, "arrive_unloading").json()["status"], "unloading")
        r = self.step(token, "deliver", {"weight": "24.82", "ticket": "P-12"}, **j)
        self.assertEqual(r.json()["status"], "delivered")
        kinds = set(TripEvent.objects.filter(trip=self.trip).values_list("kind", flat=True))
        self.assertTrue({"status", "delay"} <= kinds)

    def test_position_only_during_trip(self):
        token = self.token()
        r = self.step(token, "position", {"lat": 49.5, "lng": 34.5}, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # рейс ще заплановано — геолокацію не пишемо
        self.assertEqual(self.step(token, "position", {}, content_type="application/json").status_code, 400)

    def test_foreign_trip_not_found(self):
        token = self.token()
        self.assertEqual(self.step(token, "arrive_loading", trip=self.other_trip).status_code, 404)
        self.assertEqual(self.step(token, "fly").status_code, 404)

    def test_photo_upload(self):
        token = self.token()
        photo = SimpleUploadedFile("ticket.png", PNG, content_type="image/png")
        r = self.step(token, "photo", {"photo": photo, "note": "Талон зважування"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(TripEvent.objects.filter(trip=self.trip, kind="photo", note="Талон зважування").exists())
        text = SimpleUploadedFile("notes.txt", b"hello", content_type="text/plain")
        self.assertEqual(self.step(token, "photo", {"photo": text}).status_code, 400)

    def test_photo_with_html_or_svg_name_is_stored_as_jpg(self):
        """Аудит безпеки: тип image/* каже телефон, назву — відвідувач; HTML/SVG-розширення на диск не потрапляє."""
        token = self.token()
        for name in ("evil.html", "evil.svg", "noext"):
            photo = SimpleUploadedFile(name, PNG, content_type="image/png")
            r = self.step(token, "photo", {"photo": photo, "note": name})
            self.assertEqual(r.status_code, 200, r.content)
            event = TripEvent.objects.get(trip=self.trip, kind="photo", note=name)
            self.assertTrue(event.photo.name.endswith(".jpg"), event.photo.name)
        photo = SimpleUploadedFile("IMG_0001.HEIC", PNG, content_type="image/heic")
        self.assertEqual(self.step(token, "photo", {"photo": photo, "note": "heic"}).status_code, 200)
        self.assertTrue(TripEvent.objects.get(trip=self.trip, note="heic").photo.name.endswith(".HEIC"))

    def test_carrier_sees_access_status(self):
        self.token()
        self.client.force_login(get_user_model().objects.get(email=ZL))
        row = next(d for d in self.client.get(reverse("api:driver-list")).json() if d["id"] == self.driver.id)
        self.assertTrue(row["app_access"]["active"])


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class DriverIncidentTests(DriverTestBase):
    """Д-4: інциденти водія — у журналі рейсу; ДТП і поломка — термінові (позначка й запис в аудит)."""


    def test_accident_is_logged_and_urgent(self):
        token = self.token()
        r = self.step(token, "incident", {"kind": "accident", "note": "Зіткнення на М-03, без постраждалих"},
                      content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        e = TripEvent.objects.get(trip=self.trip, kind="accident")
        self.assertEqual(e.get_kind_display(), "⚠ ДТП")
        self.assertIn("М-03", e.note)
        self.assertTrue(AuditEntry.objects.filter(action="trip_incident", object_id=str(self.trip.pk)).exists())
        self.assertEqual(Trip.objects.get(pk=self.trip.pk).status, "planned")  # статус рейсу не змінюється

    def test_kinds_and_rules(self):
        token = self.token()
        j = {"content_type": "application/json"}
        self.assertEqual(self.step(token, "incident", {"kind": "breakdown"}, **j).status_code, 200)
        self.assertEqual(TripEvent.objects.get(trip=self.trip, kind="breakdown").note, "Поломка")
        self.assertEqual(self.step(token, "incident", {"kind": "loading_issue", "note": "Черга 40 машин"}, **j)
                         .status_code, 200)
        self.assertEqual(self.step(token, "incident", {"kind": "incident"}, **j).status_code, 400)  # «Інше» — з описом
        self.assertEqual(self.step(token, "incident", {"kind": "fire"}, **j).status_code, 400)
        self.assertEqual(self.step(token, "incident", {"kind": "status"}, **j).status_code, 400)
        r = self.step(token, "incident", {"kind": "incident", "note": "Пломба пошкоджена",
                                          "photo": SimpleUploadedFile("p.png", PNG, content_type="image/png")})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(TripEvent.objects.get(trip=self.trip, kind="incident").photo)

    def test_no_incident_after_delivery(self):
        token = self.token()
        Trip.objects.filter(pk=self.trip.pk).update(status=Trip.Status.DELIVERED)
        r = self.step(token, "incident", {"kind": "breakdown"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class DriverOfflineTests(DriverTestBase):
    """Поганий зв'язок: дії з телефона приходять пізніше й повторно — без дублікатів, з часом натискання."""

    J = {"content_type": "application/json"}

    def ago(self, **kw):
        return (timezone.now() - datetime.timedelta(**kw)).isoformat()

    def test_repeated_status_step_is_not_duplicated(self):
        token = self.token()
        body = {"client_id": "a1b2c3d4-0001", "at": self.ago(minutes=20)}
        r1 = self.step(token, "arrive_loading", body, **self.J)
        self.assertEqual(r1.status_code, 200, r1.content)
        r2 = self.step(token, "arrive_loading", body, **self.J)  # відповідь загубилась — телефон надсилає ще раз
        self.assertEqual(r2.status_code, 200, r2.content)
        self.assertTrue(r2.json()["duplicate"])
        self.assertEqual(TripEvent.objects.filter(trip=self.trip, kind="status").count(), 1)
        load = {"client_id": "a1b2c3d4-0002", "at": self.ago(minutes=5), "weight": "24,5", "ticket": "T-1"}
        self.assertEqual(self.step(token, "load", load, **self.J).json()["status"], "in_transit")
        self.assertEqual(self.step(token, "load", load, **self.J).status_code, 200)
        self.assertEqual(TripEvent.objects.filter(trip=self.trip, kind="status").count(), 2)

    def test_repeated_delay_incident_photo_position(self):
        token = self.token()
        self.step(token, "arrive_loading", **self.J)
        delay = {"client_id": "delay-000001", "minutes": 30, "reason": "Черга", "at": self.ago(minutes=3)}
        for _ in range(2):
            self.assertEqual(self.step(token, "delay", delay, **self.J).status_code, 200)
        self.assertEqual(TripEvent.objects.filter(trip=self.trip, kind="delay").count(), 1)
        inc = {"client_id": "incid-000001", "kind": "loading_issue", "note": "Відмова приймати"}
        for _ in range(2):
            self.assertEqual(self.step(token, "incident", inc, **self.J).status_code, 200)
        self.assertEqual(TripEvent.objects.filter(trip=self.trip, kind="loading_issue").count(), 1)
        for _ in range(2):
            photo = SimpleUploadedFile("t.png", PNG, content_type="image/png")
            r = self.step(token, "photo", {"photo": photo, "client_id": "photo-000001"})
            self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(TripEvent.objects.filter(trip=self.trip, kind="photo").count(), 1)
        lp = self.trip.order.loading_point
        pos = {"lat": float(lp.lat), "lng": float(lp.lng), "at": self.ago(minutes=2), "client_id": "gps-00000001"}
        for _ in range(2):
            self.assertEqual(self.step(token, "position", pos, **self.J).status_code, 200)
        self.assertEqual(Position.objects.filter(trip=self.trip).count(), 1)

    def test_same_client_id_on_other_trip_is_separate(self):
        """Ідентифікатор унікальний у межах рейсу, тож чужий рейс його не «займає»."""
        token = self.token()
        self.step(token, "delay", {"client_id": "shared-00001", "minutes": 10}, **self.J)
        TripEvent.objects.create(trip=self.other_trip, kind="note", at=timezone.now(), client_id="shared-00002")
        self.assertEqual(self.step(token, "delay", {"client_id": "shared-00002", "minutes": 10}, **self.J)
                         .status_code, 200)
        self.assertEqual(TripEvent.objects.filter(trip=self.trip, kind="delay").count(), 2)

    def test_action_time_is_when_driver_pressed(self):
        token = self.token()
        pressed = timezone.now() - datetime.timedelta(minutes=40)
        r = self.step(token, "arrive_loading", {"client_id": "time-0000001", "at": pressed.isoformat()}, **self.J)
        self.assertEqual(r.status_code, 200, r.content)
        trip = Trip.objects.get(pk=self.trip.pk)
        self.assertEqual(trip.arrived_loading_at, pressed)
        e = TripEvent.objects.get(trip=trip, client_id="time-0000001")
        self.assertEqual(e.at, pressed)
        self.assertGreater(e.received_at, pressed)  # дійшло пізніше — і це видно

    def test_step_not_earlier_than_previous(self):
        token = self.token()
        self.step(token, "arrive_loading", {"at": self.ago(minutes=10)}, **self.J)
        self.step(token, "load", {"weight": "25", "at": self.ago(minutes=30)}, **self.J)  # годинник перевели назад
        trip = Trip.objects.get(pk=self.trip.pk)
        self.assertGreaterEqual(trip.departed_loading_at, trip.arrived_loading_at)

    def test_time_checks(self):
        token = self.token()
        future = (timezone.now() + datetime.timedelta(hours=1)).isoformat()
        self.assertEqual(self.step(token, "delay", {"minutes": 10, "at": future}, **self.J).status_code, 400)
        self.assertEqual(self.step(token, "delay", {"minutes": 10, "at": self.ago(days=4)}, **self.J).status_code, 400)
        self.assertEqual(self.step(token, "delay", {"minutes": 10, "at": "вчора"}, **self.J).status_code, 400)
        self.assertEqual(self.step(token, "delay", {"minutes": 10, "client_id": "bad id!"}, **self.J).status_code, 400)
        self.assertFalse(TripEvent.objects.filter(trip=self.trip, kind="delay").exists())
        # Годинник телефона поспішає на 2 хв — приймаємо як «зараз»
        soon = (timezone.now() + datetime.timedelta(minutes=2)).isoformat()
        self.assertEqual(self.step(token, "delay", {"minutes": 10, "at": soon}, **self.J).status_code, 200)
        self.assertLessEqual(TripEvent.objects.get(trip=self.trip, kind="delay").at, timezone.now())

    def test_client_time_helper(self):
        now = timezone.now()
        self.assertEqual(client_time(None, now), now)
        self.assertEqual(client_time((timezone.localtime(now) - datetime.timedelta(hours=1)).replace(tzinfo=None).isoformat(timespec="seconds"), now).tzinfo is not None, True)


class DriverDispatcherPhoneTests(DriverTestBase):
    """«Подзвонити диспетчеру»: диспетчер перевізника з телефоном, інакше телефон компанії."""


    def setUp(self):
        get_user_model().objects.filter(memberships__company=self.driver.carrier).update(phone="")

    def make_dispatcher(self, email, phone, first="Олена"):
        user = get_user_model().objects.create_user(email, "x", first_name=first, last_name="Диспетчер", phone=phone)
        Membership.objects.create(user=user, company=self.driver.carrier, position=Membership.Position.DISPATCHER)
        return user

    def test_dispatcher_phone_preferred_over_company(self):
        carrier = self.driver.carrier
        carrier.phone = "+380441112233"
        carrier.save(update_fields=["phone"])
        token = self.token()
        self.assertEqual(self.home(token).json()["dispatcher"]["phone"], "+380441112233")
        self.make_dispatcher("no-phone@example.com", "")  # без телефону — не рахується
        self.assertEqual(self.home(token).json()["dispatcher"]["phone"], "+380441112233")
        self.make_dispatcher("olena@example.com", "+380671234567")
        d = self.home(token).json()["dispatcher"]
        self.assertEqual(d, {"name": "Олена Диспетчер", "phone": "+380671234567"})

    def test_issuer_dispatcher_first(self):
        self.make_dispatcher("first@example.com", "+380670000001", first="Перший")
        issuer = get_user_model().objects.get(email=ZL)
        issuer.phone = "+380670000002"
        issuer.save(update_fields=["phone"])
        Membership.objects.filter(user=issuer).update(position=Membership.Position.DISPATCHER, is_active=True)
        token = self.token()  # посилання надсилає саме він
        self.assertEqual(self.home(token).json()["dispatcher"]["phone"], "+380670000002")

    def test_no_phone_no_button(self):
        carrier = self.driver.carrier
        carrier.phone = ""
        carrier.save(update_fields=["phone"])
        token = self.token()
        self.assertIsNone(self.home(token).json()["dispatcher"])
