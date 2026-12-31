"""Дії угоди з кабінетів: кожну дію може виконати лише відповідна сторона."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from fleet.models import Tractor
from orders.models import Allocation, CargoType, Offer, Order
from points.models import Point
from trips.models import Trip

AGRO = "logist@agro-shid.example"        # замовник
ZL = "dispatch@zernolog.example"         # перевізник, зерновози
DK = "dispatch@dnipro-cargo.example"     # перевізник
PT = "dispatch@pivdentrans.example"      # перевізник
NYVA = "agronom@nyva.example"            # відправник, не замовник і не перевізник


class DealFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=io.StringIO())
        cls.nyva_point = Point.objects.filter(company__code="99000102").first()
        cls.terminal_point = Point.objects.filter(company__code="99000105").first()
        cls.corn = CargoType.objects.get(name="Кукурудза")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, name, data=None, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    def order_payload(self, **kw):
        data = {
            "shipper": self.nyva_point.company_id, "consignee": self.terminal_point.company_id,
            "loading_point": self.nyva_point.id, "unloading_point": self.terminal_point.id,
            "cargo_type": self.corn.id, "cargo_name": "Кукурудза 3 клас", "cargo_price_per_t": "8500",
            "total_t": "100", "trip_t": "25", "body": "grain", "date_from": "2026-12-28",
            "date_to": "2027-01-05", "rate_unit": "per_t", "budget_rate": "1800", "distance_km": "480",
        }
        data.update(kw)
        return data

    def create_published(self):
        self.login(AGRO)
        r = self.post("order-create", self.order_payload(publish=True))
        self.assertEqual(r.status_code, 201, r.content)
        return Order.objects.get(pk=r.json()["id"])

    # --- створення ---

    def test_customer_creates_draft_and_publishes(self):
        self.login(AGRO)
        r = self.post("order-create", self.order_payload())
        self.assertEqual(r.status_code, 201, r.content)
        order = Order.objects.get(pk=r.json()["id"])
        self.assertEqual(order.status, Order.Status.DRAFT)
        self.assertEqual(order.customer.code, "99000101")
        self.assertEqual(self.post("order-publish", None, order.id).status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PUBLISHED)

    def test_only_customer_company_can_create(self):
        for email in (ZL, NYVA):
            self.login(email)
            self.assertEqual(self.post("order-create", self.order_payload()).status_code, 403, email)

    def test_validation_message_in_ukrainian(self):
        self.login(AGRO)
        r = self.post("order-create", self.order_payload(date_to="2026-12-01"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("date_to", r.json()["errors"])
        r = self.post("order-create", self.order_payload(loading_point=self.terminal_point.id))
        self.assertEqual(r.status_code, 400)
        self.assertIn("loading_point", r.json()["errors"])

    def test_catalog_lists_points_by_purpose(self):
        self.login(AGRO)
        self.assertTrue(self.client.get(reverse("api:catalog")).json()["cargo_types"])
        data = self.client.get(reverse("api:catalog-parties")).json()
        shipper_points = {p["id"] for c in data["shippers"] for p in c["points"]}
        self.assertIn(self.nyva_point.id, shipper_points)
        self.assertNotIn(self.terminal_point.id, shipper_points)

    # --- ринок і пропозиції ---

    def test_market_shows_published_orders_with_matching_body(self):
        order = self.create_published()
        self.login(ZL)
        numbers = {o["number"] for o in self.client.get(reverse("api:market")).json()}
        self.assertIn(order.number, numbers)
        self.assertNotIn(1042, numbers)  # уже виконується
        reefer = self.create_published_reefer()
        self.login(ZL)
        numbers = {o["number"] for o in self.client.get(reverse("api:market")).json()}
        self.assertNotIn(reefer.number, numbers)  # у Зерно-Логістик немає рефрижератора

    def create_published_reefer(self):
        self.login(AGRO)
        r = self.post("order-create", self.order_payload(body="reefer", temperature="+2…+6 °C", publish=True))
        self.assertEqual(r.status_code, 201, r.content)
        return Order.objects.get(pk=r.json()["id"])

    def test_market_shows_budget_but_not_foreign_offers(self):
        order = self.create_published()
        self.login(DK)
        self.post("market-offer", {"rate": "1750", "trips": 2}, order.id)
        self.login(ZL)
        row = next(o for o in self.client.get(reverse("api:market")).json() if o["number"] == order.number)
        self.assertEqual(row["budget_rate"], 1800)
        self.assertEqual(row["my_offers"], [])

    def test_carrier_offer_and_rules(self):
        order = self.create_published()
        self.login(ZL)
        r = self.post("market-offer", {"rate": "1750", "trips": 3, "comment": "Два зерновози"}, order.id)
        self.assertEqual(r.status_code, 201, r.content)
        r = self.post("market-offer", {"rate": "1700", "trips": 1}, order.id)
        self.assertEqual(r.status_code, 400)  # друга нова пропозиція того самого перевізника
        r = self.post("market-offer", {"rate": "1700", "trips": 1}, 10**6)
        self.assertEqual(r.status_code, 404)
        self.login(NYVA)
        self.assertEqual(self.post("market-offer", {"rate": "1", "trips": 1}, order.id).status_code, 404)

    def test_too_many_trips_rejected(self):
        order = self.create_published()
        self.login(ZL)
        r = self.post("market-offer", {"rate": "1750", "trips": 9}, order.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Вільних рейсів", r.json()["detail"])

    def test_withdraw_only_own(self):
        order = self.create_published()
        self.login(ZL)
        offer_id = self.post("market-offer", {"rate": "1750", "trips": 2}, order.id).json()["offer"]
        self.login(DK)
        self.assertEqual(self.post("offer-withdraw", None, offer_id).status_code, 404)
        self.login(ZL)
        self.assertEqual(self.post("offer-withdraw", None, offer_id).status_code, 200)
        self.assertEqual(Offer.objects.get(pk=offer_id).status, Offer.Status.WITHDRAWN)

    # --- прийняття, підпис, рейс ---

    def test_full_deal(self):
        order = self.create_published()
        self.login(ZL)
        zl_offer = self.post("market-offer", {"rate": "1750", "trips": 4}, order.id).json()["offer"]
        self.login(DK)
        dk_offer = self.post("market-offer", {"rate": "1790", "trips": 2}, order.id).json()["offer"]

        # прийняти може лише замовник
        self.login(ZL)
        self.assertEqual(self.post("offer-accept", {}, zl_offer).status_code, 404)
        self.login(AGRO)
        r = self.post("offer-accept", {"trips": 4}, zl_offer)
        self.assertEqual(r.status_code, 200, r.content)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONTRACTING)  # 4 з 4 рейсів розподілено
        self.assertEqual(Offer.objects.get(pk=dk_offer).status, Offer.Status.REJECTED)
        allocation = Allocation.objects.get(pk=r.json()["allocation"])

        # підпис: спершу замовник, потім перевізник
        self.login(ZL)
        self.assertEqual(self.post("allocation-sign", None, allocation.id).status_code, 400)
        self.login(DK)
        self.assertEqual(self.post("allocation-sign", None, allocation.id).status_code, 404)
        self.login(AGRO)
        self.assertEqual(self.post("allocation-sign", None, allocation.id).json()["side"], "customer")
        self.login(ZL)
        self.assertEqual(self.post("allocation-sign", None, allocation.id).json()["side"], "carrier")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.IN_PROGRESS)

        # рейс: лише свій тягач, причіп і водій підставляються з прив'язок
        own = Tractor.objects.filter(carrier__code="99000109").first()
        foreign = Tractor.objects.exclude(carrier__code="99000109").first()
        r = self.post("trip-create", {"allocation": allocation.id, "tractor": foreign.id, "date": "2026-12-29"})
        self.assertEqual(r.status_code, 404)
        r = self.post("trip-create", {"allocation": allocation.id, "tractor": own.id, "date": "2027-02-01"})
        self.assertEqual(r.status_code, 400)  # поза періодом замовлення
        r = self.post("trip-create", {"allocation": allocation.id, "tractor": own.id, "date": "2026-12-29"})
        self.assertEqual(r.status_code, 201, r.content)
        trip = Trip.objects.get(pk=r.json()["id"])
        self.assertEqual(trip.order_ref, f"{order.number}/01")  # № ТТН — у серії відправника (хвиля 5)
        self.assertIsNotNone(trip.driver)
        self.assertIsNotNone(trip.trailer)

        # чужий перевізник не створить рейс у цій частині
        self.login(DK)
        dk_tractor = Tractor.objects.filter(carrier__code="99000111").first()
        r = self.post("trip-create", {"allocation": allocation.id, "tractor": dk_tractor.id, "date": "2026-12-29"})
        self.assertEqual(r.status_code, 404)

        # скасувати запланований рейс може його перевізник
        self.login(ZL)
        self.assertEqual(self.post("trip-cancel", None, trip.id).status_code, 200)
        trip.refresh_from_db()
        self.assertEqual(trip.status, Trip.Status.CANCELLED)

    def test_tractor_assignments_on_date(self):
        self.login(ZL)
        rows = self.client.get(reverse("api:tractor-list"), {"on": "2026-12-29"}).json()
        self.assertTrue(all(r["driver_today"] and r["trailer_today"] for r in rows))
        rows = self.client.get(reverse("api:tractor-list"), {"on": "2026-01-01"}).json()
        self.assertTrue(all(r["driver_today"] is None for r in rows))
        self.assertEqual(self.client.get(reverse("api:tractor-list"), {"on": "2026-13-01"}).status_code, 200)
