"""Відгуки перевізників про замовників і рейтинг замовника (рішення 29.12.2026, хвиля 2)."""

import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from companies.models import Company, Membership
from notifications.models import Notification
from trips.models import CustomerReview, Trip, customer_rating

AGRO = "logist@agro-shid.example"        # замовник рейсів 1042
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/01…05 (сам у компанії — може все)
DK = "dispatch@dnipro-cargo.example"     # інший перевізник
TERMINAL = "terminal@chzt.example"       # одержувач


class CustomerReviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=1)
        cls.moving = Trip.objects.filter(allocation__carrier=cls.trip.allocation.carrier).exclude(
            status=Trip.Status.DELIVERED).first()
        cls.agro = cls.trip.allocation.order.customer

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def url(self, trip):
        return reverse("api:trip-customer-review", args=[trip.id])

    def post(self, trip, rating, comment="", **criteria):
        return self.client.post(self.url(trip), {"rating": rating, "comment": comment, "criteria": criteria},
                                content_type="application/json")

    def test_carrier_reviews_customer_with_criteria(self):
        self.login(PT)
        state = self.client.get(self.url(self.trip)).json()
        self.assertTrue(state["can_write"])
        self.assertEqual([c["key"] for c in state["criteria"]], ["payment", "idle", "weight"])
        r = self.post(self.trip, 4, "Простояли на вивантаженні", payment=5, idle=2, weight=5)
        self.assertEqual(r.status_code, 200, r.content)
        review = CustomerReview.objects.get(trip=self.trip)
        self.assertEqual((review.customer, review.rating, review.payment, review.idle, review.weight),
                         (self.agro, 4, 5, 2, 5))
        self.assertTrue(AuditEntry.objects.filter(action="customer_review_created").exists())
        # замовник отримує сповіщення
        note = Notification.objects.get(kind=Notification.Kind.CUSTOMER_REVIEW)
        self.assertEqual(note.company, self.agro)
        self.assertIn(Trip.objects.get(allocation__order__number=1042, seq=1).ttn_number, note.text)
        # змінити протягом 7 днів; критерій можна прибрати
        r = self.post(self.trip, 3, "", payment=4)
        self.assertEqual(r.status_code, 200)
        review.refresh_from_db()
        self.assertEqual((review.rating, review.payment, review.idle), (3, 4, None))
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.CUSTOMER_REVIEW).count(), 1)

    def test_validation_delivery_and_edit_window(self):
        self.login(PT)
        self.assertEqual(self.post(self.trip, 6).status_code, 400)
        self.assertEqual(self.post(self.trip, 4, payment=0).status_code, 400)
        self.assertEqual(self.post(self.trip, 4, "x" * 501).status_code, 400)
        self.assertEqual(self.post(self.moving, 5).status_code, 400)
        self.assertFalse(CustomerReview.objects.exists())
        self.post(self.trip, 5)
        CustomerReview.objects.filter(trip=self.trip).update(created_at=timezone.now() - timedelta(days=8))
        self.assertEqual(self.post(self.trip, 1).status_code, 400)
        self.assertEqual(CustomerReview.objects.get(trip=self.trip).rating, 5)

    def test_only_trip_carrier_writes(self):
        self.login(AGRO)
        self.assertEqual(self.post(self.trip, 5).status_code, 403)
        self.login(DK)  # чужий рейс — «не знайдено»
        self.assertEqual(self.post(self.trip, 5).status_code, 404)
        self.login(TERMINAL)
        self.assertEqual(self.client.get(self.url(self.trip)).status_code, 404)

    def test_rating_and_visibility(self):
        self.login(PT)
        self.post(self.trip, 5, payment=5)
        self.post(Trip.objects.get(allocation__order__number=1042, seq=2), 4, payment=3, weight=4)
        rating = customer_rating(self.agro.id)
        self.assertEqual((rating["average"], rating["count"]), (4.5, 2))
        self.assertEqual(rating["criteria"], {"payment": 4.0, "idle": None, "weight": 4.0})
        url = reverse("api:customer-reviews", args=[self.agro.id])
        # інший акредитований перевізник бачить відгуки без назви автора
        Company.objects.filter(memberships__user__email=DK).update(accreditation=Company.Accreditation.BASIC)
        self.login(DK)
        data = self.client.get(url).json()
        self.assertEqual(data["rating"]["count"], 2)
        self.assertNotIn("carrier", data["reviews"][0])
        self.assertFalse(data["can_reply"])
        # сам замовник бачить, хто залишив
        self.login(AGRO)
        data = self.client.get(url).json()
        self.assertEqual(data["reviews"][0]["carrier"], str(self.trip.allocation.carrier))
        self.assertTrue(data["can_reply"])
        # одержувач (не перевізник і не сам замовник) — не бачить
        self.login(TERMINAL)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_not_accredited_carrier_gets_explanation(self):
        self.login(PT)
        self.post(self.trip, 2, "Затримали оплату")
        company = Company.objects.create(legal_form="ТОВ", name="Новий перевізник", code="12345670",
                                         legal_address="Київ", is_carrier=True)
        user = get_user_model().objects.create_user("new-carrier@test.example", "s3cret-pass-1")
        Membership.objects.create(user=user, company=company, position="director", is_admin=True)
        self.client.force_login(user)
        r = self.client.get(reverse("api:customer-reviews", args=[self.agro.id]))
        self.assertEqual(r.status_code, 403)
        self.assertIn("акредитовані перевізники", r.json()["detail"])
        self.assertNotIn("Затримали", r.content.decode())

    def test_customer_replies_once(self):
        self.login(PT)
        self.post(self.trip, 2, "Довгий простій")
        review = CustomerReview.objects.get(trip=self.trip)
        reply_url = reverse("api:customer-review-reply", args=[review.id])
        self.assertEqual(self.client.post(reply_url, {"text": "Ні"}, content_type="application/json").status_code, 404)
        self.login(AGRO)
        self.assertTrue(self.client.get(self.url(self.trip)).json()["can_reply"])
        r = self.client.post(reply_url, {"text": "Черга на терміналі, вже домовились"}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        note = Notification.objects.get(kind=Notification.Kind.REVIEW_REPLIED)
        self.assertEqual(note.user.email, PT)
        r = self.client.post(reply_url, {"text": "Ще"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(CustomerReview.objects.get(pk=review.pk).reply, "Черга на терміналі, вже домовились")


class CustomerRatingOnMarketTests(TestCase):
    """Рейтинг замовника — у списку доступних замовлень і в панелі угоди на карті."""

    @classmethod
    def setUpTestData(cls):
        out = io.StringIO()
        call_command("load_demo_trips", stdout=out)
        call_command("load_demo_colleagues", stdout=out)
        call_command("load_demo_market", stdout=out)

    def test_rating_for_accredited_carrier_only(self):
        from orders.models import Order

        user = get_user_model().objects.get(email="logist@zernolog.example")
        self.client.force_login(user)
        listed = self.client.get(reverse("api:market"), {"limit": 100}).json()["results"]
        order = Order.objects.get(pk=next(o["id"] for o in listed))
        trip = Trip.objects.filter(status=Trip.Status.DELIVERED).first()
        CustomerReview.objects.create(trip=trip, customer=order.customer, carrier=trip.allocation.carrier,
                                      rating=4, payment=5, idle=3)
        listed = {o["id"]: o for o in self.client.get(reverse("api:market"), {"limit": 100}).json()["results"]}
        self.assertEqual(listed[order.id]["customer_rating"]["average"], 4.0)
        d = self.client.get(reverse("api:market-detail", args=[order.id])).json()
        self.assertEqual(d["customer_info"]["rating"]["count"], 1)
        self.assertEqual(d["customer_info"]["rating"]["criteria"]["payment"], 5.0)
        self.assertTrue(d["customer_info"]["reviews_visible"])
        # неакредитований перевізник рейтингу не бачить
        Company.objects.filter(memberships__user=user).update(accreditation=Company.Accreditation.NONE)
        self.client.force_login(get_user_model().objects.get(pk=user.pk))
        listed = {o["id"]: o for o in self.client.get(reverse("api:market"), {"limit": 100}).json()["results"]}
        self.assertIsNone(listed[order.id]["customer_rating"])
        d = self.client.get(reverse("api:market-detail", args=[order.id])).json()
        self.assertIsNone(d["customer_info"]["rating"])
        self.assertFalse(d["customer_info"]["reviews_visible"])
