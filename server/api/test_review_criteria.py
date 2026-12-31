"""Критерії у відгуку замовника про перевізника й сповіщення перевізнику про відгук (хвиля 4)."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from companies.models import Company
from notifications.models import Notification
from trips.models import Review, Trip, carrier_rating

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/01…05 (сам у компанії — може все)


class ReviewCriteriaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=1)
        cls.pt = Company.objects.get(code="99000108")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, data):
        return self.client.post(reverse("api:trip-review", args=[self.trip.id]), data, content_type="application/json")

    def test_criteria_saved_shown_and_averaged(self):
        self.login(AGRO)
        state = self.client.get(reverse("api:trip-review", args=[self.trip.id])).json()
        self.assertEqual([c["key"] for c in state["criteria"]], ["punctuality", "cargo_condition", "documents"])
        r = self.post({"rating": 4, "criteria": {"punctuality": 3, "cargo_condition": 5}, "comment": "Запізнились"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["review"]["criteria"], {"punctuality": 3, "cargo_condition": 5, "documents": None})
        review = Review.objects.get(trip=self.trip)
        self.assertEqual((review.punctuality, review.cargo_condition, review.documents), (3, 5, None))
        # другий відгук без критеріїв (як старі) — середні критеріїв рахуються лише з оцінених
        other = Trip.objects.get(allocation__order__number=1042, seq=2)
        Review.objects.create(trip=other, carrier=self.pt, customer=other.order.customer, rating=2)
        rating = carrier_rating(self.pt.id)
        self.assertEqual(rating["count"], 2)
        self.assertEqual(rating["average"], 3.0)
        self.assertEqual(rating["criteria"], {"punctuality": 3.0, "cargo_condition": 5.0, "documents": None})
        # список відгуків про перевізника — з назвами критеріїв і середніми
        data = self.client.get(reverse("api:carrier-reviews", args=[self.pt.id])).json()
        self.assertEqual(len(data["criteria"]), 3)
        self.assertEqual(data["rating"]["criteria"]["punctuality"], 3.0)
        # зміна відгуку може прибрати критерій
        r = self.post({"rating": 5, "criteria": {"punctuality": 4}})
        self.assertEqual(r.status_code, 200)
        review.refresh_from_db()
        self.assertEqual((review.rating, review.punctuality, review.cargo_condition), (5, 4, None))

    def test_criteria_validation(self):
        self.login(AGRO)
        r = self.post({"rating": 4, "criteria": {"documents": 7}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("documents", r.json())
        self.assertFalse(Review.objects.exists())
        self.assertEqual(self.post({"criteria": {"documents": 4}}).status_code, 400)  # загальна — обов'язкова

    def test_carrier_notified_about_review(self):
        self.login(AGRO)
        self.post({"rating": 3, "comment": "Можна краще"})
        notes = Notification.objects.filter(kind=Notification.Kind.CARRIER_REVIEW, company=self.pt)
        self.assertEqual(notes.count(), 1)
        self.assertIn("3 з 5", notes.get().text)
        self.assertEqual(notes.get().link, f"/cabinet/trips/{self.trip.id}")
        self.assertEqual(notes.get().user.email, PT)
        # замовник собі сповіщення не отримує
        self.assertFalse(Notification.objects.filter(kind=Notification.Kind.CARRIER_REVIEW,
                                                     company=self.trip.order.customer).exists())
        # зміна відгуку — ще одне сповіщення
        self.post({"rating": 2})
        self.assertEqual(notes.count(), 2)
        self.assertIn("змінив відгук", notes.order_by("-id").first().text)
