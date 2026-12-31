"""Дашборди за період (api/analytics.py): права (чуже не видно, диспетчер без сум) і правильність агрегатів."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from billing import services as billing
from companies.models import Company, Membership
from trips.models import Trip
from trips.services import idle_time

AGRO = "logist@agro-shid.example"            # замовник 1042 (логіст — бачить суми)
AGRO_DISPATCH = "dispatch@agro-shid.example"  # диспетчер замовника — без сум
ZL = "dispatch@zernolog.example"             # перевізник частини 1042 (диспетчер)
ZL_DIRECTOR = "director@zernolog.example"
NYVA = "agronom@nyva.example"                # відправник 1042
TERMINAL = "terminal@chzt.example"           # одержувач
MLYN = "lab@stolychnyi-mlyn.example"         # не перевізник


def D(v) -> Decimal:
    """Число з JSON (там Decimal приходить як число) — у Decimal без похибки float."""
    return Decimal(str(v))


@override_settings(PLATFORM_FEE_PER_T="10")
class AnalyticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        call_command("load_demo_colleagues", stdout=io.StringIO())
        today = timezone.localdate()
        cls.d_from, cls.d_to = today - datetime.timedelta(days=30), today + datetime.timedelta(days=5)
        cls.period = {"date_from": cls.d_from.isoformat(), "date_to": cls.d_to.isoformat()}

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def get(self, role, **params):
        return self.client.get(reverse("api:analytics", args=[role]), {**self.period, **params})

    def data(self, role, **params):
        r = self.get(role, **params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def company(self, email) -> Company:
        return Membership.objects.get(user__email=email).company

    def trips(self, **flt):
        return (Trip.objects.filter(date__gte=self.d_from, date__lte=self.d_to, **flt)
                .exclude(status=Trip.Status.CANCELLED).select_related("allocation__order"))

    # --- права ------------------------------------------------------------------------------------

    def test_requires_login_and_own_role(self):
        self.assertIn(self.get("customer").status_code, (401, 403))
        self.login(MLYN)
        self.assertEqual(self.get("carrier").status_code, 403)  # такої ролі в компанії немає
        self.assertEqual(self.get("pirate").status_code, 400)
        self.login(AGRO)
        self.assertEqual(self.get("customer", date_from="2027-02-30").status_code, 400)
        self.assertEqual(self.get("customer", date_from="2027-01-10", date_to="2027-01-01").status_code, 400)
        self.assertEqual(self.get("customer", date_from="2020-01-01", date_to="2027-01-01").status_code, 400)

    def test_carrier_sees_only_own_trips(self):
        self.login(ZL)
        zl = self.company(ZL)
        d = self.data("carrier")
        self.assertEqual(d["summary"]["trips"], self.trips(allocation__carrier=zl).count())
        self.assertEqual(sum(r["trips"] for r in d["sections"]["by_day"]), d["summary"]["trips"])
        own_plates = set(zl.tractor_set.values_list("plate", flat=True))
        self.assertTrue({r["plate"] for r in d["sections"]["trucks"]} <= own_plates)

    def test_dispatcher_sees_no_money(self):
        self.login(ZL)  # після load_demo_colleagues у компанії кілька людей — диспетчер без сум
        d = self.data("carrier")
        self.assertFalse(d["money"])
        self.assertNotIn("revenue", d["summary"])
        self.assertNotIn("freight", d["sections"]["by_day"][0])
        self.login(AGRO_DISPATCH)
        d = self.data("customer")
        self.assertFalse(d["money"])
        for key in ("freight", "idle_uah", "shortage_uah", "reserved_uah"):
            self.assertNotIn(key, d["summary"])
        self.assertEqual(d["sections"]["routes"], [])
        self.assertNotIn("amount", d["sections"]["idle"][0])
        # і у файлі Excel/CSV немає колонок із грошима
        r = self.client.get(reverse("api:report", args=["analytics"]),
                            {**self.period, "role": "carrier", "section": "by_day", "format": "csv"})
        self.assertEqual(r.status_code, 403)  # у диспетчера замовника немає ролі перевізника
        self.login(ZL)
        r = self.client.get(reverse("api:report", args=["analytics"]),
                            {**self.period, "role": "carrier", "section": "by_day", "format": "csv"})
        self.assertEqual(r.status_code, 200)
        head = b"".join(r.streaming_content).decode("utf-8-sig").splitlines()[0]
        self.assertNotIn("грн", head)

    # --- агрегати ---------------------------------------------------------------------------------

    def test_customer_totals_match_billing(self):
        self.login(AGRO)
        agro = self.company(AGRO)
        d = self.data("customer")
        self.assertTrue(d["money"])
        trips = list(self.trips(allocation__order__customer=agro).prefetch_related("queue_visits"))
        self.assertEqual(d["summary"]["trips"], len(trips))
        paid = [t for t in trips if not t.allocation.own_fleet]
        freight = sum((billing.amounts(t)["freight"] for t in paid), Decimal("0"))
        self.assertEqual(D(d["summary"]["freight"]), freight)
        idle = sum((idle_time(t)["amount"] for t in paid), Decimal("0"))
        self.assertEqual(D(d["summary"]["idle_uah"]), idle)
        delivered = [t for t in trips if t.status == Trip.Status.DELIVERED]
        self.assertEqual(D(d["summary"]["tonnes"]), sum(t.unloaded_t for t in delivered))
        self.assertEqual(sum(D(r["tonnes"]) for r in d["sections"]["by_day"]), D(d["summary"]["tonnes"]))
        self.assertEqual(sum(D(r["freight"]) for r in d["sections"]["routes"]), freight)
        shortage = sum(max(t.loaded_t - t.unloaded_t, 0) for t in trips if t.loaded_t and t.unloaded_t)
        self.assertEqual(D(d["summary"]["shortage_t"]), shortage)
        # план проти факту: факт замовлення 1042 — доставлені тонни за талонами
        row = next(r for r in d["sections"]["orders"] if r["number"] == 1042)
        fact = sum(t.unloaded_t for t in Trip.objects.filter(allocation__order__number=1042, status="delivered"))
        self.assertEqual(D(row["fact_t"]), fact)

    def test_customer_reserve_counts(self):
        self.login(AGRO)
        agro = self.company(AGRO)
        trip = self.trips(allocation__order__customer=agro, allocation__contract_status="signed",
                          allocation__own_fleet=False).filter(payment__isnull=True).first()
        before = self.data("customer")["summary"]
        billing.reserve(trip)
        after = self.data("customer")["summary"]
        self.assertEqual(after["reserved_trips"], before["reserved_trips"] + 1)
        self.assertEqual(after["not_reserved_trips"], before["not_reserved_trips"] - 1)
        self.assertGreater(D(after["reserved_uah"]), D(before["reserved_uah"]))

    def test_carrier_revenue_for_director(self):
        self.login(ZL_DIRECTOR)
        zl = self.company(ZL)
        d = self.data("carrier")
        self.assertTrue(d["money"])
        expected = sum((billing.amounts(t)["freight"] for t in self.trips(allocation__carrier=zl)), Decimal("0"))
        self.assertEqual(D(d["summary"]["revenue"]), expected)

    def test_consignee_sees_loaded_cars_and_heatmap(self):
        self.login(TERMINAL)
        term = self.company(TERMINAL)
        d = self.data("consignee")
        arrived = [t for t in self.trips(departed_loading_at__isnull=False) if t.cur_consignee_id == term.id
                   and t.arrived_unloading_at]
        self.assertEqual(d["summary"]["cars"], len(arrived))
        self.assertEqual(sum(r["cars"] for r in d["sections"]["heatmap"]), len(arrived))
        self.assertNotIn("freight", d["summary"])
        for r in d["sections"]["heatmap"]:
            self.assertTrue(1 <= r["weekday"] <= 7 and 0 <= r["hour"] <= 23)

    def test_shipper_tonnes_loaded(self):
        self.login(NYVA)
        nyva = self.company(NYVA)
        d = self.data("shipper")
        arrived = self.trips(allocation__order__shipper=nyva, arrived_loading_at__isnull=False)
        self.assertEqual(d["summary"]["cars"], arrived.count())
        self.assertEqual(D(d["summary"]["tonnes"]), sum((t.loaded_t or 0) for t in arrived))

    def test_excel_export(self):
        self.login(AGRO)
        url = reverse("api:report", args=["analytics"])
        r = self.client.get(url, {**self.period, "role": "customer", "section": "routes"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        self.assertEqual(self.client.get(url, {**self.period, "role": "customer", "section": "x"}).status_code, 400)

    def test_no_query_per_trip(self):
        """Кількість запитів не залежить від кількості рейсів (агрегати в базі, пов'язане — пачкою)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        for email, role in ((AGRO, "customer"), (ZL_DIRECTOR, "carrier"), (TERMINAL, "consignee"), (NYVA, "shipper")):
            self.login(email)
            with CaptureQueriesContext(connection) as ctx:
                self.data(role)
            self.assertLess(len(ctx.captured_queries), 30, f"{role}: {len(ctx.captured_queries)} запитів")


@override_settings(PLATFORM_FEE_PER_T="10")
class OperatorAnalyticsTests(TestCase):
    """Сторінка оператора в адмінці: лише staff; дохід 10 грн/т і пільгові місяці окремо."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        today = timezone.localdate()
        cls.d_from, cls.d_to = today - datetime.timedelta(days=30), today + datetime.timedelta(days=5)
        cls.staff = get_user_model().objects.create_user("op@example.com", "x", is_staff=True)

    def trips(self):
        return (Trip.objects.filter(date__gte=self.d_from, date__lte=self.d_to, allocation__own_fleet=False)
                .exclude(status=Trip.Status.CANCELLED))

    def test_only_staff(self):
        url = reverse("admin-analytics")
        self.client.force_login(get_user_model().objects.get(email=AGRO))
        self.assertEqual(self.client.get(url).status_code, 302)  # на вхід в адмінку
        self.client.force_login(self.staff)
        r = self.client.get(url, {"date_from": self.d_from.isoformat(), "date_to": self.d_to.isoformat()})
        self.assertContains(r, "Дохід платформи")
        r = self.client.get(url, {"date_from": self.d_from.isoformat(), "date_to": self.d_to.isoformat(),
                                  "format": "xlsx"})
        self.assertIn("spreadsheetml", r["Content-Type"])

    def test_revenue_with_welcome_month(self):
        from billing.models import CompanyTariff

        from .analytics_admin import operator_data

        agro = Membership.objects.get(user__email=AGRO).company
        CompanyTariff.objects.create(company=agro, fee_per_t=Decimal("0"), valid_from=self.d_from,
                                     valid_to=self.d_to, welcome=True)
        trips = list(self.trips().select_related("allocation__order"))
        weight = lambda t: t.unloaded_t if t.unloaded_t is not None else t.planned_t  # noqa: E731
        welcome = [t for t in trips if t.allocation.order.customer_id == agro.id]
        others = [t for t in trips if t.allocation.order.customer_id != agro.id]
        rev = operator_data(self.d_from, self.d_to)["revenue"]
        self.assertEqual(rev["welcome_trips"], len(welcome))
        self.assertEqual(rev["welcome_t"], sum(weight(t) for t in welcome))
        self.assertEqual(rev["welcome_foregone"], sum(10 * weight(t) for t in welcome))
        self.assertEqual(rev["fee"], sum((Decimal(10) * weight(t)).quantize(Decimal("0.01")) for t in others))
