"""Страхування вантажу замовлення: дані поліса вносить замовник, видно в картці рейсу й ТТН."""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditEntry
from trips.models import Trip

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник
TERMINAL = "terminal@chzt.example"       # одержувач
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний


class InsuranceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=1)
        cls.order = cls.trip.allocation.order

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, data):
        return self.client.post(reverse("api:order-insurance", args=[self.order.id]), data,
                                content_type="application/json")

    def test_customer_sets_insurance_shown_in_trip(self):
        self.login(AGRO)
        r = self.post({"insured": True, "insured_sum": "2 500 000,50", "insurer": "СК «Тест»",
                       "policy_number": "П-123"})
        self.assertEqual(r.status_code, 200, r.content)
        self.order.refresh_from_db()
        self.assertTrue(self.order.insured)
        self.assertEqual(self.order.insured_sum, Decimal("2500000.50"))
        self.login(TERMINAL)  # учасник рейсу бачить страхування в картці рейсу
        t = self.client.get(reverse("api:trip-detail", args=[self.trip.id])).json()
        self.assertEqual(t["insurance"]["policy_number"], "П-123")
        self.assertTrue(AuditEntry.objects.filter(action="order_insurance").exists())

    def test_validation_and_unset(self):
        self.login(AGRO)
        r = self.post({"insured": True, "insured_sum": "", "insurer": "", "policy_number": ""})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.json()), {"insured_sum", "insurer", "policy_number"})
        self.post({"insured": True, "insured_sum": "100", "insurer": "СК", "policy_number": "1"})
        r = self.post({"insured": False})
        self.assertEqual(r.status_code, 200)
        self.order.refresh_from_db()
        self.assertFalse(self.order.insured)
        self.assertIsNone(self.order.insured_sum)

    def test_only_customer(self):
        for email in (PT, TERMINAL, MLYN):
            self.login(email)
            r = self.post({"insured": True, "insured_sum": "100", "insurer": "СК", "policy_number": "1"})
            self.assertEqual(r.status_code, 404, email)
