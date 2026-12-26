"""Фінанси (З-5, Р-4): фрахт, комісія 3 %, резерв і виплата перевізнику."""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from billing import services as billing
from orders.models import Allocation
from trips.models import Trip

AGRO = "logist@agro-shid.example"        # замовник
ZL = "dispatch@zernolog.example"         # перевізник рейсу 1042/09
NYVA = "agronom@nyva.example"            # відправник
TERMINAL = "terminal@chzt.example"       # одержувач
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний


@override_settings(PLATFORM_COMMISSION_PERCENT="3")
class FinanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(ttn_number="1042/09")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def reserve(self, trip=None):
        return self.client.post(reverse("api:trip-reserve", args=[(trip or self.trip).id]))

    def finance(self):
        return self.client.get(reverse("api:finance")).json()

    def row(self, section, trip=None):
        data = self.finance()[section]
        return next(r for r in data["rows"] if r["id"] == (trip or self.trip).id)

    def test_amounts_planned_then_actual(self):
        t = self.trip
        rate = t.allocation.rate
        a = billing.amounts(t)
        self.assertFalse(a["final"])
        self.assertEqual(a["freight"], billing.money(rate * t.planned_t))
        self.assertEqual(a["commission"], billing.money(a["freight"] * Decimal("0.03")))
        self.assertEqual(a["total"], a["freight"] + a["commission"])
        t.unloaded_t = Decimal("24.5")
        a = billing.amounts(t)
        self.assertTrue(a["final"])
        self.assertEqual(a["freight"], billing.money(rate * Decimal("24.5")))

    def test_reserve_only_by_customer_once(self):
        self.login(ZL)
        self.assertEqual(self.reserve().status_code, 404)
        self.login(MLYN)
        self.assertEqual(self.reserve().status_code, 404)
        self.login(AGRO)
        self.assertTrue(self.row("customer")["can_reserve"])
        r = self.reserve()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "reserved")
        self.assertEqual(Decimal(str(r.json()["reserved_amount"])), billing.amounts(self.trip)["total"])
        self.assertEqual(self.reserve().status_code, 400)

    def test_no_reserve_before_contract_signed(self):
        Allocation.objects.filter(pk=self.trip.allocation_id).update(
            contract_status=Allocation.ContractStatus.SIGNED_CUSTOMER)
        self.login(AGRO)
        self.assertFalse(self.row("customer")["can_reserve"])
        r = self.reserve()
        self.assertEqual(r.status_code, 400)
        self.assertIn("договір", r.json()["detail"])

    def test_paid_after_consignee_signs(self):
        self.login(AGRO)
        self.reserve()
        step = lambda s, d=None: self.client.post(  # noqa: E731
            reverse("api:trip-step", args=[self.trip.id, s]), d or {}, content_type="application/json")
        self.login(NYVA)
        step("load", {"weight": "25"})
        self.login(TERMINAL)
        step("arrive_unloading")
        step("deliver", {"weight": "24.9"})
        self.login(ZL)
        self.assertEqual(self.row("carrier")["status"], "reserved")  # ще не підписано
        self.login(TERMINAL)
        step("sign")
        self.login(ZL)
        row = self.row("carrier")
        self.assertEqual(row["status"], "paid")
        self.assertIsNotNone(row["paid_at"])
        self.assertTrue(row["final"])

    def test_carrier_does_not_see_commission_and_strangers_see_nothing(self):
        self.login(ZL)
        data = self.finance()
        self.assertIsNone(data["customer"])
        row = self.row("carrier")
        self.assertNotIn("commission", row)
        self.assertNotIn("total", row)
        self.login(MLYN)
        data = self.finance()
        ids = {r["id"] for sec in ("customer", "carrier") if data[sec] for r in data[sec]["rows"]}
        self.assertNotIn(self.trip.id, ids)

    def test_cancelled_reserved_trip_is_refunded(self):
        self.login(AGRO)
        self.reserve()
        Trip.objects.filter(pk=self.trip.pk).update(status=Trip.Status.CANCELLED)
        self.assertEqual(self.row("customer")["status"], "refund")
