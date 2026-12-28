"""Простої на завантаженні й вивантаженні: розрахунок, рядок у рахунку на фрахт, хто що бачить.

Демо-умови (load_demo_orders): №1042 — 3 год безкоштовно на точці, 350 грн/год понад норму.
Демо-рейси (load_demo_trips): 1042/01 без простою; 1042/02 вантажилась 3 год 30 хв;
1042/04 вивантажувалась 4 год 35 хв; 1042/09 зараз на завантаженні.
"""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from orders.models import CargoType, Order
from points.models import Point
from trips.models import Trip
from trips.services import _idle_point, idle_time

from . import invoices, services
from .models import Invoice

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/01…05
ZL = "dispatch@zernolog.example"         # перевізник 1042/09, на ринку бачить №1048
NYVA = "agronom@nyva.example"            # відправник
TERMINAL = "terminal@chzt.example"       # одержувач
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний

T0 = datetime.datetime(2026, 12, 20, 7, 0, tzinfo=datetime.UTC)
H = datetime.timedelta(hours=1)
MIN = datetime.timedelta(minutes=1)


class IdlePointTests(SimpleTestCase):
    """Простій на точці = (виїзд − прибуття) − норма, не менше 0, повними чвертями години вниз."""

    def calc(self, stay, free="3", rate="300"):
        return _idle_point(T0, T0 + stay, Decimal(free), Decimal(rate))

    def test_within_norm(self):
        for stay in (0 * MIN, 55 * MIN, 3 * H):
            p = self.calc(stay)
            self.assertEqual((p["over_hours"], p["amount"]), (Decimal(0), Decimal("0.00")), stay)

    def test_over_norm_rounded_down_to_quarter(self):
        cases = [(3 * H + 14 * MIN, "0"), (3 * H + 15 * MIN, "0.25"), (3 * H + 44 * MIN, "0.5"),
                 (5 * H + 40 * MIN, "2.5"), (7 * H, "4")]
        for stay, hours in cases:
            p = self.calc(stay)
            self.assertEqual(p["over_hours"], Decimal(hours), stay)
            self.assertEqual(p["amount"], (Decimal(hours) * 300).quantize(Decimal("0.01")), stay)
        self.assertEqual(self.calc(5 * H + 40 * MIN)["stay_min"], 340)

    def test_fractional_norm_and_zero_rate(self):
        self.assertEqual(self.calc(3 * H, free="2.5")["over_hours"], Decimal("0.5"))
        p = self.calc(6 * H, rate="0")
        self.assertEqual((p["over_hours"], p["amount"]), (Decimal(3), Decimal("0.00")))

    def test_not_departed_yet(self):
        p = _idle_point(T0, None, Decimal(3), Decimal(300), now=T0 + 4 * H)
        self.assertIsNone(p["over_hours"])
        self.assertIsNone(p["amount"])
        self.assertEqual(p["elapsed_min"], 240)

    def test_not_arrived(self):
        p = _idle_point(None, None, Decimal(3), Decimal(300))
        self.assertEqual((p["over_hours"], p["elapsed_min"]), (None, None))


@override_settings(PLATFORM_COMMISSION_PERCENT="3")
class IdleTripTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        trips = Trip.objects.select_related("allocation__order")
        cls.plain = trips.get(ttn_number="1042/01")
        cls.loading = trips.get(ttn_number="1042/02")
        cls.unloading = trips.get(ttn_number="1042/04")
        cls.live = trips.get(ttn_number="1042/09")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def trip_json(self, trip):
        r = self.client.get(reverse("api:trip-detail", args=[trip.id]))
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    # --- розрахунок за кроками рейсу ---

    def test_demo_terms(self):
        order = self.plain.order
        self.assertEqual((order.free_hours, order.idle_rate), (Decimal(3), Decimal(350)))

    def test_trip_idle(self):
        i = idle_time(self.plain)
        self.assertTrue(i["final"])
        self.assertEqual((i["over_hours"], i["amount"]), (Decimal(0), Decimal(0)))

        i = idle_time(self.loading)  # 07:40 → 11:10: 3 год 30 хв, понад норму 0,5 год
        self.assertEqual(i["loading"]["over_hours"], Decimal("0.5"))
        self.assertEqual(i["unloading"]["over_hours"], Decimal(0))
        self.assertEqual(i["amount"], Decimal("175.00"))

        i = idle_time(self.unloading)  # вивантаження 4 год 35 хв: понад норму 1 год 35 хв → 1,5 год
        self.assertEqual(i["unloading"]["stay_min"], 275)
        self.assertEqual(i["unloading"]["over_hours"], Decimal("1.5"))
        self.assertEqual(i["amount"], Decimal("525.00"))

    def test_trip_still_loading(self):
        i = idle_time(self.live)
        self.assertFalse(i["final"])
        self.assertIsNone(i["loading"]["over_hours"])
        self.assertIsNotNone(i["loading"]["elapsed_min"])
        self.assertIsNone(i["unloading"]["arrived_at"])
        self.assertEqual(i["amount"], Decimal(0))

    # --- рахунок на фрахт ---

    def test_invoice_has_idle_line(self):
        inv = self.unloading.invoices.get(kind=Invoice.Kind.FREIGHT)
        freight = services.amounts(self.unloading)["freight"]
        self.assertEqual((inv.idle_hours, inv.idle_price, inv.idle_total),
                         (Decimal("1.5"), Decimal(350), Decimal("525.00")))
        self.assertEqual(inv.total, freight + Decimal("525.00"))
        self.assertEqual(inv.vat, invoices.vat_of(inv.total, inv.vat_payer))
        self.assertIn("вивантаження 1,5 год", inv.idle_description)
        lines = invoices.document(inv)["lines"]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["total"], freight)
        self.assertEqual((lines[1]["quantity"], lines[1]["unit"], lines[1]["total"]),
                         (Decimal("1.5"), "год", Decimal("525.00")))

    def test_no_idle_line_without_idle(self):
        inv = self.plain.invoices.get(kind=Invoice.Kind.FREIGHT)
        self.assertEqual((inv.idle_total, inv.idle_description), (Decimal(0), ""))
        self.assertEqual(len(invoices.document(inv)["lines"]), 1)

    def test_no_commission_on_idle_and_reserve_unchanged(self):
        a = services.amounts(self.unloading)
        com = self.unloading.invoices.get(kind=Invoice.Kind.COMMISSION)
        self.assertEqual(com.total, services.money(a["freight"] * Decimal("0.03")))
        self.assertEqual(a["total"], a["freight"] + a["commission"])  # без простою
        self.assertEqual(services.reserve(self.unloading).reserved_amount, a["total"])
        self.assertEqual(a["idle"], Decimal("525.00"))

    def test_zero_rate_no_line(self):
        Order.objects.filter(pk=self.plain.order.pk).update(idle_rate=0)
        trip = Trip.objects.get(pk=self.loading.pk)
        self.assertEqual(invoices.idle_line(trip)["idle_total"], Decimal(0))
        self.assertEqual(idle_time(trip)["loading"]["over_hours"], Decimal("0.5"))  # простій видно й без оплати

    # --- хто що бачить ---

    def test_trip_card_customer_and_carrier_see_amount(self):
        for email in (AGRO, PT):
            self.login(email)
            idle = self.trip_json(self.unloading)["idle"]
            self.assertEqual(Decimal(str(idle["amount"])), Decimal("525"), email)
            self.assertEqual(Decimal(str(idle["rate"])), Decimal("350"), email)

    def test_trip_card_shipper_consignee_see_hours_only(self):
        for email in (NYVA, TERMINAL):
            self.login(email)
            idle = self.trip_json(self.unloading)["idle"]
            self.assertEqual(Decimal(str(idle["unloading"]["over_hours"])), Decimal("1.5"), email)
            self.assertIsNone(idle["rate"], email)
            self.assertIsNone(idle["amount"], email)
            self.assertIsNone(idle["unloading"]["amount"], email)

    def test_stranger_sees_no_trip(self):
        self.login(MLYN)
        self.assertEqual(self.client.get(reverse("api:trip-detail", args=[self.unloading.id])).status_code, 404)

    def test_order_terms_visibility(self):
        order = self.plain.order
        url = reverse("api:order-detail", args=[order.id])
        self.login(AGRO)
        data = self.client.get(url).json()
        self.assertEqual((Decimal(data["free_hours"]), Decimal(data["idle_rate"])), (Decimal(3), Decimal(350)))
        self.login(NYVA)
        data = self.client.get(url).json()
        self.assertEqual(Decimal(data["free_hours"]), Decimal(3))
        self.assertIsNone(data["idle_rate"])

    def test_market_carrier_sees_terms_before_offer(self):
        self.login(ZL)
        rows = {o["number"]: o for o in self.client.get(reverse("api:market")).json()}
        self.assertEqual((Decimal(rows[1048]["free_hours"]), Decimal(rows[1048]["idle_rate"])),
                         (Decimal(4), Decimal(400)))

    def test_finance_rows_and_totals(self):
        self.login(AGRO)
        data = self.client.get(reverse("api:finance")).json()["customer"]
        row = next(r for r in data["rows"] if r["id"] == self.unloading.id)
        self.assertEqual(Decimal(str(row["idle"])), Decimal("525"))
        self.assertEqual(Decimal(str(row["total"])), Decimal(str(row["freight"])) + Decimal(str(row["commission"])))
        self.assertGreaterEqual(Decimal(str(data["totals"]["idle"])), Decimal("700"))  # 175 + 525 (+ інші)
        self.login(PT)
        row = next(r for r in self.client.get(reverse("api:finance")).json()["carrier"]["rows"]
                   if r["id"] == self.loading.id)
        self.assertEqual(Decimal(str(row["idle"])), Decimal("175"))


class IdleTermsInOrderFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=io.StringIO())
        cls.nyva = Point.objects.filter(company__code="99000102").first()
        cls.terminal = Point.objects.filter(company__code="99000105").first()

    def payload(self, **kw):
        return {
            "shipper": self.nyva.company_id, "consignee": self.terminal.company_id,
            "loading_point": self.nyva.id, "unloading_point": self.terminal.id,
            "cargo_type": CargoType.objects.get(name="Кукурудза").id, "cargo_name": "Кукурудза 3 клас",
            "total_t": "100", "trip_t": "25", "body": "grain", "date_from": "2026-12-28",
            "date_to": "2027-01-05", "rate_unit": "per_t", **kw,
        }

    def create(self, **kw):
        self.client.force_login(get_user_model().objects.get(email=AGRO))
        return self.client.post(reverse("api:order-create"), self.payload(**kw), content_type="application/json")

    def test_defaults(self):
        r = self.create()
        self.assertEqual(r.status_code, 201, r.content)
        order = Order.objects.get(pk=r.json()["id"])
        self.assertEqual((order.free_hours, order.idle_rate), (Decimal(3), Decimal(0)))

    def test_customer_sets_terms(self):
        r = self.create(free_hours="2.5", idle_rate="400")
        self.assertEqual(r.status_code, 201, r.content)
        order = Order.objects.get(pk=r.json()["id"])
        self.assertEqual((order.free_hours, order.idle_rate), (Decimal("2.5"), Decimal(400)))

    def test_invalid_terms(self):
        self.assertEqual(self.create(idle_rate="-5").status_code, 400)
        self.assertEqual(self.create(free_hours="100").status_code, 400)
