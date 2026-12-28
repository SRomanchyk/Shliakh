"""Відгуки й рейтинг перевізника."""

import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from companies.models import Company
from trips.models import Review, Trip, carrier_rating

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/01…05
DK = "dispatch@dnipro-cargo.example"     # перевізник рейсів 1036
TERMINAL = "terminal@chzt.example"       # одержувач
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний


class ReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(ttn_number="1042/01")
        cls.moving = Trip.objects.get(ttn_number="1042/09")
        cls.pt = Company.objects.get(code="99000108")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, trip, rating, comment=""):
        return self.client.post(reverse("api:trip-review", args=[trip.id]),
                                {"rating": rating, "comment": comment}, content_type="application/json")

    def test_customer_reviews_delivered_trip(self):
        self.login(AGRO)
        state = self.client.get(reverse("api:trip-review", args=[self.trip.id])).json()
        self.assertTrue(state["can_write"])
        self.assertIsNone(state["review"])
        r = self.post(self.trip, 4, "Вчасно")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["review"]["rating"], 4)
        self.assertTrue(r.json()["can_edit"])
        review = Review.objects.get(trip=self.trip)
        self.assertEqual(review.carrier, self.pt)
        self.assertTrue(AuditEntry.objects.filter(action="review_created").exists())
        # змінити протягом 7 днів — той самий відгук
        r = self.post(self.trip, 2, "Передумав")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Review.objects.filter(trip=self.trip).count(), 1)
        self.assertEqual(Review.objects.get(trip=self.trip).rating, 2)
        self.assertTrue(AuditEntry.objects.filter(action="review_updated").exists())

    def test_edit_window_closes_after_7_days(self):
        self.login(AGRO)
        self.post(self.trip, 5)
        Review.objects.filter(trip=self.trip).update(created_at=timezone.now() - timedelta(days=8))
        r = self.post(self.trip, 1)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Review.objects.get(trip=self.trip).rating, 5)
        self.assertFalse(self.client.get(reverse("api:trip-review", args=[self.trip.id])).json()["can_edit"])

    def test_validation_and_not_before_delivery(self):
        self.login(AGRO)
        self.assertEqual(self.post(self.trip, 6).status_code, 400)
        self.assertEqual(self.post(self.trip, 0).status_code, 400)
        self.assertEqual(self.post(self.trip, 3, "x" * 501).status_code, 400)
        r = self.post(self.moving, 5)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Review.objects.exists())

    def test_only_customer_writes_participants_see(self):
        self.login(PT)
        self.assertEqual(self.post(self.trip, 5).status_code, 403)
        self.login(AGRO)
        self.post(self.trip, 5, "Добре")
        self.login(PT)  # перевізник бачить відгук про себе
        state = self.client.get(reverse("api:trip-review", args=[self.trip.id])).json()
        self.assertEqual(state["review"]["rating"], 5)
        self.assertFalse(state["can_write"])
        for email in (TERMINAL, MLYN, DK):  # одержувач рейсу й сторонні — «не знайдено»
            self.login(email)
            self.assertEqual(self.client.get(reverse("api:trip-review", args=[self.trip.id])).status_code, 404)

    def test_rating_average_and_visibility(self):
        self.login(AGRO)
        self.post(self.trip, 5)
        self.post(Trip.objects.get(ttn_number="1042/02"), 4)
        self.assertEqual(carrier_rating(self.pt.id), {"average": 4.5, "count": 2})
        url = reverse("api:carrier-reviews", args=[self.pt.id])
        r = self.client.get(url).json()  # замовник, з яким перевізник має договір
        self.assertEqual(r["rating"]["count"], 2)
        self.assertNotIn("customer", r["reviews"][0])
        self.login(PT)  # сам перевізник бачить, хто залишив відгук
        r = self.client.get(url).json()
        self.assertEqual(r["reviews"][0]["customer"], "ТОВ «Агро-Схід»")
        self.login(MLYN)  # не має з перевізником справ
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_rating_in_order_offers_and_allocations(self):
        self.login(AGRO)
        self.post(self.trip, 3)
        order = self.trip.allocation.order
        data = self.client.get(reverse("api:order-detail", args=[order.id])).json()
        alloc = next(a for a in data["allocations"] if a["carrier"]["id"] == self.pt.id)
        self.assertEqual(alloc["carrier_rating"], {"average": 3.0, "count": 1})
