"""Строк відкриття спору про недостачу — 24 години після приймання (хвиля 4, рішення 29.12.2026 хвилі 2)."""

import datetime
import io

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from trips import services as trip_services
from trips.models import Dispute, Trip, shortage_dispute_until

AGRO = "logist@agro-shid.example"        # замовник 1042


@override_settings(SHORTAGE_DISPUTE_HOURS=24)
class ShortageDeadlineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.get(allocation__order__number=1042, seq=1)  # доставлено
        cls.moving = Trip.objects.get(allocation__order__number=1042, seq=7)  # у дорозі — приймання ще не було

    def setUp(self):
        self.client.force_login(get_user_model().objects.get(email=AGRO))

    def accepted_hours_ago(self, hours):
        Trip.objects.filter(pk=self.trip.pk).update(delivered_at=timezone.now() - datetime.timedelta(hours=hours))
        self.trip.refresh_from_db()

    def open(self, trip, reason):
        return self.client.post(reverse("api:trip-dispute", args=[trip.id]),
                                {"reason": reason, "description": "Недостача за талоном одержувача"},
                                content_type="application/json")

    def detail(self, trip):
        return self.client.get(reverse("api:trip-detail", args=[trip.id])).json()

    def test_within_24_hours_shortage_allowed_with_hint(self):
        self.accepted_hours_ago(2)
        data = self.detail(self.trip)
        self.assertEqual(data["shortage_dispute"]["hours"], 24)
        self.assertFalse(data["shortage_dispute"]["expired"])
        self.assertIn("shortage", [r["value"] for r in data["dispute_reasons"]])
        r = self.open(self.trip, "shortage")
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertTrue(Dispute.objects.filter(trip=self.trip, reason="shortage").exists())

    def test_after_24_hours_shortage_refused_other_reasons_work(self):
        self.accepted_hours_ago(25)
        data = self.detail(self.trip)
        self.assertTrue(data["shortage_dispute"]["expired"])
        self.assertNotIn("shortage", [r["value"] for r in data["dispute_reasons"]])
        self.assertTrue(data["can_open_dispute"])  # інші причини лишаються
        r = self.open(self.trip, "shortage")
        self.assertEqual(r.status_code, 400)
        self.assertIn("24 год після приймання", r.json()["detail"])
        self.assertFalse(Dispute.objects.filter(trip=self.trip, reason="shortage").exists())
        self.assertEqual(self.open(self.trip, "damage").status_code, 200)

    def test_before_acceptance_no_deadline(self):
        self.assertIsNone(shortage_dispute_until(self.moving))
        self.assertIsNone(self.detail(self.moving)["shortage_dispute"])
        self.assertEqual(self.open(self.moving, "shortage").status_code, 200)

    def test_setting_and_service_override(self):
        self.accepted_hours_ago(30)
        with override_settings(SHORTAGE_DISPUTE_HOURS=48):
            self.assertFalse(self.detail(self.trip)["shortage_dispute"]["expired"])
        with self.assertRaises(ValidationError):
            trip_services.open_dispute(self.trip, self.trip.order.customer, "customer", "shortage", "Недостача 1 т")
        # демо-дані з минулими датами — без перевірки строку
        d = trip_services.open_dispute(self.trip, self.trip.order.customer, "customer", "shortage", "Недостача 1 т",
                                       late_ok=True)
        self.assertEqual(d.reason, "shortage")
