"""Власний транспорт замовника (рішення 30.12.2026): частина рейсів свого замовлення — власним автопарком,
без договору-заявки, рахунків, резерву й плати платформи; рейси (ТТН), водій, вага й прогрес — як завжди."""

import csv
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from billing import services as billing
from billing.models import Invoice
from companies.models import Company, Membership
from fleet.models import Trailer
from orders import services as order_services
from orders.models import Allocation, Offer, Order
from trips import services as trip_services
from trips.models import Trip

OWN = "logist@poltava-agro.example"      # замовник із власним автопарком (компанія з однієї людини)
ZL = "dispatch@zernolog.example"         # найманий перевізник
TERMINAL = "terminal@chzt.example"       # одержувач
AGRO = "logist@agro-shid.example"        # чужий замовник


def quiet(name, **kw):
    call_command(name, stdout=io.StringIO(), **kw)


@override_settings(PLATFORM_FEE_PER_T="10")
class OwnFleetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        quiet("load_demo_fleet")  # автопарк найманих перевізників (для пропозицій)
        quiet("load_demo_own_fleet")
        cls.company = Company.objects.get(code="99000112")
        cls.order = Order.objects.get(customer=cls.company, notes__startswith="[демо: свій транспорт]")

    def setUp(self):
        self.order.refresh_from_db()

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, name, data=None, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    @property
    def own(self) -> Allocation:
        return self.order.allocations.get(own_fleet=True)

    def delivered(self) -> Trip:
        return self.own.trips_set.get(status=Trip.Status.DELIVERED)

    # --- демо й модель ---

    def test_demo_order(self):
        a = self.own
        self.assertEqual((a.trips, a.carrier_id, a.offer_id, a.rate), (3, self.company.id, None, 0))
        self.assertEqual(a.contract_status, Allocation.ContractStatus.SIGNED)
        self.assertEqual(a.contract_number, "")
        self.assertEqual((self.order.planned_trips, self.order.free_trips), (8, 5))
        self.assertEqual(self.order.status, Order.Status.PUBLISHED)
        self.assertEqual(a.trips_set.count(), 2)
        self.assertEqual(a.used_trips, 2)
        self.assertEqual(Invoice.objects.filter(trip__allocation=a).count(), 0)  # рахунків не виставлено
        self.assertTrue(self.delivered().own_fleet)
        self.assertEqual(a.carrier_label, f"Свій транспорт ({self.company})")

    def test_own_fleet_only_for_customer_itself(self):
        zl = Company.objects.get(code="99000109")
        a = Allocation(order=self.order, carrier=zl, own_fleet=True, trips=1, rate=0)
        with self.assertRaises(ValidationError):
            a.full_clean()

    def test_progress_counts_own_trips(self):
        progress = self.client_order()["progress"]
        self.assertEqual(Decimal(str(progress["delivered_t"])), Decimal("24.88"))
        self.assertEqual(progress["delivered_trips"], 1)

    def client_order(self):
        self.login(OWN)
        r = self.client.get(reverse("api:order-detail", args=[self.order.id]))
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_order_detail_marks_own_allocation(self):
        data = self.client_order()
        row = next(a for a in data["allocations"] if a["own_fleet"])
        self.assertEqual((row["rate"], row["amount"], row["used_trips"]), (None, None, 2))
        self.assertTrue(any(c.startswith("Свій транспорт") for c in data["carriers"]))
        self.assertIn("customer", data["my_roles"])
        self.assertIn("carrier", data["my_roles"])

    # --- взяти й повернути рейси ---

    def test_take_reduces_free_trips_on_market(self):
        self.login(OWN)
        r = self.post("order-own-trips", {"trips": 2}, self.order.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["trips"], r.json()["free_trips"]), (5, 3))
        self.assertEqual(self.order.allocations.filter(own_fleet=True).count(), 1)  # та сама частина
        self.login(ZL)
        row = next(o for o in self.client.get(reverse("api:market")).json() if o["id"] == self.order.id)
        self.assertEqual(row["free_trips"], 3)

    def test_take_validation(self):
        self.login(OWN)
        r = self.post("order-own-trips", {"trips": 6}, self.order.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Вільних рейсів у замовленні: 5", r.json()["detail"])
        self.assertEqual(self.post("order-own-trips", {"trips": "0"}, self.order.id).status_code, 400)
        self.assertEqual(self.post("order-own-trips", {"trips": "abc"}, self.order.id).status_code, 400)

    def test_take_needs_carrier_role_and_trailer(self):
        self.login(OWN)
        Company.objects.filter(pk=self.company.pk).update(is_carrier=False)
        r = self.post("order-own-trips", {"trips": 1}, self.order.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("перевізник", r.json()["detail"])
        Company.objects.filter(pk=self.company.pk).update(is_carrier=True)
        Trailer.objects.filter(carrier=self.company).update(is_active=False)
        r = self.post("order-own-trips", {"trips": 1}, self.order.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("причепа", r.json()["detail"])

    def test_take_only_by_customer_with_position(self):
        self.login(ZL)
        self.assertEqual(self.post("order-own-trips", {"trips": 1}, self.order.id).status_code, 404)
        # диспетчер у компанії з кількох людей замовлень не змінює
        User = get_user_model()
        disp = User.objects.create(email="disp@poltava-agro.example")
        Membership.objects.create(user=disp, company=self.company, position=Membership.Position.DISPATCHER)
        self.client.force_login(disp)
        self.assertEqual(self.post("order-own-trips", {"trips": 1}, self.order.id).status_code, 403)

    def test_take_all_rejects_offers_then_release_returns_to_market(self):
        self.login(ZL)
        r = self.post("market-offer", {"rate": "1600", "trips": 2}, self.order.id)
        self.assertEqual(r.status_code, 201, r.content)
        offer = Offer.objects.get(pk=r.json()["offer"])
        self.login(OWN)
        r = self.post("order-own-trips", {"trips": 5}, self.order.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.IN_PROGRESS)  # договорів немає — одразу «виконується»
        offer.refresh_from_db()
        self.assertEqual(offer.status, Offer.Status.REJECTED)
        r = self.post("allocation-release", {"trips": 2}, self.own.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.order.refresh_from_db()
        self.assertEqual((self.order.status, self.order.free_trips), (Order.Status.PUBLISHED, 2))

    def test_take_all_with_unsigned_contract_goes_to_contracting(self):
        self.login(ZL)
        offer_id = self.post("market-offer", {"rate": "1600", "trips": 2}, self.order.id).json()["offer"]
        order_services.accept_offer(Offer.objects.get(pk=offer_id))
        self.login(OWN)
        self.assertEqual(self.post("order-own-trips", {"trips": 3}, self.order.id).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CONTRACTING)

    def test_release_only_unused(self):
        self.login(OWN)
        r = self.post("allocation-release", {"trips": 2}, self.own.id)  # 3 рейси, 2 уже заплановано
        self.assertEqual(r.status_code, 400)
        self.assertIn("Невикористаних власних рейсів: 1", r.json()["detail"])
        r = self.post("allocation-release", {"trips": 1}, self.own.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.own.trips, 2)
        self.assertEqual(self.post("allocation-release", {"trips": 1}, self.own.id).status_code, 400)

    def test_release_deletes_empty_part_without_trips(self):
        Trip.objects.filter(allocation__order=self.order).delete()
        self.login(OWN)
        r = self.post("allocation-release", {"trips": 3}, self.own.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(self.order.allocations.filter(own_fleet=True).exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.free_trips, 8)

    def test_release_not_for_hired_carrier_part(self):
        self.login(ZL)
        offer_id = self.post("market-offer", {"rate": "1600", "trips": 1}, self.order.id).json()["offer"]
        part = order_services.accept_offer(Offer.objects.get(pk=offer_id))
        self.login(OWN)
        self.assertEqual(self.post("allocation-release", {"trips": 1}, part.id).status_code, 404)

    # --- рейси: так само, як у перевізника ---

    def test_assign_own_trip_from_own_fleet(self):
        self.login(OWN)
        from fleet.models import Tractor
        tractor = Tractor.objects.filter(carrier=self.company).order_by("id").first()
        r = self.post("trip-create", {"allocation": self.own.id, "tractor": tractor.id,
                                      "date": self.order.date_from.isoformat()})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(r.json()["own_fleet"])
        # усі 3 власні рейси заплановано — четвертий не можна
        r = self.post("trip-create", {"allocation": self.own.id, "tractor": tractor.id,
                                      "date": self.order.date_from.isoformat()})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Своїм транспортом", r.json()["detail"])

    def test_foreign_tractor_not_allowed(self):
        self.login(OWN)
        from fleet.models import Tractor
        foreign = Tractor.objects.exclude(carrier=self.company).first()
        r = self.post("trip-create", {"allocation": self.own.id, "tractor": foreign.id,
                                      "date": self.order.date_from.isoformat()})
        self.assertEqual(r.status_code, 404)  # чужий автопарк недоступний: субпідрядники заборонені

    # --- гроші й документи: немає ---

    def test_no_money_for_own_trip(self):
        t = self.delivered()
        a = billing.amounts(t)
        self.assertEqual((a["freight"], a["commission"], a["total"], a["idle"]), (0, 0, 0, 0))
        self.assertTrue(a["own_fleet"])
        self.assertEqual(billing.status(t), (billing.OWN, None))
        self.assertFalse(billing.can_reserve(t))
        with self.assertRaises(ValidationError):
            billing.reserve(t)
        self.login(OWN)
        self.assertEqual(self.post("trip-reserve", {}, t.id).status_code, 400)

    def test_no_invoices_contract_or_signing(self):
        t = self.delivered()
        self.login(OWN)
        data = self.client.get(reverse("api:trip-invoices", args=[t.id])).json()
        self.assertEqual((data["available"], data["kinds"], data["invoices"]), (False, [], []))
        self.assertEqual(self.client.get(reverse("api:allocation-contract", args=[self.own.id])).status_code, 404)
        self.assertEqual(self.post("allocation-sign", {}, self.own.id).status_code, 400)

    def test_finance_marks_own_trips_without_sums(self):
        self.login(OWN)
        data = self.client.get(reverse("api:finance")).json()
        rows = data["customer"]["rows"]
        self.assertTrue(rows and all(r["own_fleet"] for r in rows))
        row = rows[0]
        self.assertEqual((row["partner"], row["status"], row["rate"]), ("Свій транспорт", "own", None))
        self.assertEqual(Decimal(str(row["commission"])), 0)
        self.assertFalse(row["can_reserve"])
        self.assertEqual(Decimal(str(data["customer"]["totals"]["commission"])), 0)
        self.assertEqual(data["customer"]["counts"]["own"], 2)
        self.assertIsNone(data["carrier"])  # та сама компанія не бачить свої рейси вдруге як перевізник

    def report(self, kind):
        r = self.client.get(reverse("api:report", args=[kind]), {"format": "csv"})
        self.assertEqual(r.status_code, 200)
        rows = list(csv.reader(io.StringIO(b"".join(r.streaming_content).decode("utf-8-sig")), delimiter=";"))
        return [dict(zip(rows[0], row)) for row in rows[1:]]

    def test_reports_mark_own_trips(self):
        self.login(OWN)
        trips = self.report("trips")
        self.assertEqual(len(trips), 2)
        self.assertTrue(all(r["Свій транспорт"] == "так" and r["Фрахт, грн"] == "" for r in trips))
        finance = self.report("finance")
        self.assertTrue(all(r["Свій транспорт"] == "так" and r["Плата платформи, грн"] == "" for r in finance))
        self.assertEqual({r["Контрагент"] for r in finance}, {"Свій транспорт"})
        orders = self.report("orders")
        self.assertTrue(any("Свій транспорт" in v for r in orders for v in r.values()))

    # --- спори, компенсації, відгуки: не сам із собою ---

    def test_dispute_not_between_customer_and_itself(self):
        t = self.delivered()
        self.login(OWN)
        self.assertFalse(self.client.get(reverse("api:trip-detail", args=[t.id])).json()["can_open_dispute"])
        r = self.post("trip-dispute", {"reason": "shortage", "description": "Недостача 0,4 т"}, t.id)
        self.assertEqual(r.status_code, 400)
        with self.assertRaises(ValidationError):
            trip_services.open_dispute(t, self.company, "customer", "shortage", "Недостача 0,4 т")
        # одержувач (інша компанія) може відкрити спір — відповідає перевізник, тобто замовник
        self.login(TERMINAL)
        self.assertTrue(self.client.get(reverse("api:trip-detail", args=[t.id])).json()["can_open_dispute"])
        r = self.post("trip-dispute", {"reason": "damage", "description": "Пошкоджено тент"}, t.id)
        self.assertEqual(r.status_code, 200, r.content)

    def test_no_review_about_itself(self):
        t = self.delivered()
        self.login(OWN)
        state = self.client.get(reverse("api:trip-review", args=[t.id])).json()
        self.assertFalse(state["can_write"])
        self.assertEqual(self.post("trip-review", {"rating": 5}, t.id).status_code, 400)

    def test_close_notifications_skip_own_part(self):
        self.assertEqual(trip_services.order_carriers(self.order), [])
