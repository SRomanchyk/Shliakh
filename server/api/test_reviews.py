"""Відгуки й рейтинг перевізника."""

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
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=1)
        cls.moving = Trip.objects.get(allocation__order__number=1042, seq=9)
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
        self.post(Trip.objects.get(allocation__order__number=1042, seq=2), 4)
        self.assertEqual({k: v for k, v in carrier_rating(self.pt.id).items() if k != "criteria"}, {"average": 4.5, "count": 2})
        url = reverse("api:carrier-reviews", args=[self.pt.id])
        r = self.client.get(url).json()  # замовник, з яким перевізник має договір
        self.assertEqual(r["rating"]["count"], 2)
        self.assertNotIn("customer", r["reviews"][0])
        self.login(PT)  # сам перевізник бачить, хто залишив відгук
        r = self.client.get(url).json()
        self.assertEqual(r["reviews"][0]["customer"], "ТОВ «Агро-Схід»")
        self.assertIsNone(r["reviews"][0]["reply"])
        self.assertTrue(r["can_reply"])
        self.login(DK)  # інший перевізник (не замовник) — не бачить
        self.assertEqual(self.client.get(url).status_code, 404)

    def _customer_company(self, accreditation=Company.Accreditation.BASIC, **flags):
        company = Company.objects.create(legal_form="ТОВ", name="Новий замовник", code="12345670",
                                         legal_address="Київ", accreditation=accreditation, **flags)
        user = get_user_model().objects.create_user("new-customer@test.example", "s3cret-pass-1")
        Membership.objects.create(user=user, company=company, position="director", is_admin=True)
        return user

    def test_any_customer_sees_reviews_without_name(self):
        """Відгуки бачать усі акредитовані замовники, навіть без спільних угод з перевізником."""
        self.login(AGRO)
        self.post(self.trip, 4, "Нормально")
        self.client.force_login(self._customer_company(is_customer=True))
        r = self.client.get(reverse("api:carrier-reviews", args=[self.pt.id]))
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual(data["rating"]["count"], 1)
        self.assertFalse(data["can_reply"])
        self.assertNotIn("customer", data["reviews"][0])  # хто залишив — не розкриваємо
        self.assertNotIn("ttn_number", data["reviews"][0])

    def test_not_accredited_customer_gets_explanation(self):
        self.login(AGRO)
        self.post(self.trip, 4, "Нормально")
        self.client.force_login(self._customer_company(accreditation=Company.Accreditation.NONE, is_customer=True))
        r = self.client.get(reverse("api:carrier-reviews", args=[self.pt.id]))
        self.assertEqual(r.status_code, 403)
        self.assertIn("акредитовані замовники", r.json()["detail"])
        self.assertNotIn("Нормально", r.content.decode())

    def test_non_customer_does_not_see_reviews(self):
        self.client.force_login(self._customer_company(is_consignee=True))
        self.assertEqual(self.client.get(reverse("api:carrier-reviews", args=[self.pt.id])).status_code, 404)

    def reply(self, review, text):
        return self.client.post(reverse("api:review-reply", args=[review.id]), {"text": text},
                                content_type="application/json")

    def test_carrier_replies_once(self):
        self.login(AGRO)
        self.post(self.trip, 2, "Запізнилися")
        review = Review.objects.get(trip=self.trip)
        self.assertEqual(self.reply(review, "Ми не винні").status_code, 404)  # замовник не відповідає
        self.login(DK)  # чужий перевізник — «не знайдено»
        self.assertEqual(self.reply(review, "Хм").status_code, 404)
        self.login(PT)
        state = self.client.get(reverse("api:trip-review", args=[self.trip.id])).json()
        self.assertTrue(state["can_reply"])
        self.assertEqual(self.reply(review, "   ").status_code, 400)
        self.assertEqual(self.reply(review, "x" * (Review.REPLY_MAX + 1)).status_code, 400)
        r = self.reply(review, "Черга на елеваторі, вибачте")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["reply"]["text"], "Черга на елеваторі, вибачте")
        self.assertTrue(AuditEntry.objects.filter(action="review_replied").exists())
        # замовник, який залишив відгук, отримує сповіщення; сам перевізник — ні
        note = Notification.objects.get(kind=Notification.Kind.REVIEW_REPLIED)
        self.assertEqual(note.user.email, AGRO)
        self.assertIn(Trip.objects.get(allocation__order__number=1042, seq=1).ttn_number, note.text)
        # вдруге — ні
        r = self.reply(review, "Ще раз")
        self.assertEqual(r.status_code, 400)
        review.refresh_from_db()
        self.assertEqual(review.reply, "Черга на елеваторі, вибачте")
        self.assertFalse(self.client.get(reverse("api:trip-review", args=[self.trip.id])).json()["can_reply"])
        # відповідь бачать замовники під відгуком
        self.login(AGRO)
        state = self.client.get(reverse("api:trip-review", args=[self.trip.id])).json()
        self.assertEqual(state["review"]["reply"]["text"], "Черга на елеваторі, вибачте")
        self.assertFalse(state["can_reply"])
        listing = self.client.get(reverse("api:carrier-reviews", args=[self.pt.id])).json()
        self.assertEqual(listing["reviews"][0]["reply"]["text"], "Черга на елеваторі, вибачте")
        self.assertIsNotNone(listing["reviews"][0]["reply"]["created_at"])

    def test_blocked_carrier_cannot_reply(self):
        self.login(AGRO)
        self.post(self.trip, 3)
        review = Review.objects.get(trip=self.trip)
        Company.objects.filter(pk=self.pt.pk).update(blocked_at=timezone.now(), block_reason="тест")
        self.login(PT)
        self.assertEqual(self.reply(review, "Відповідь").status_code, 403)
        review.refresh_from_db()
        self.assertIsNone(review.replied_at)

    def test_rating_in_order_offers_and_allocations(self):
        self.login(AGRO)
        self.post(self.trip, 3)
        order = self.trip.allocation.order
        data = self.client.get(reverse("api:order-detail", args=[order.id])).json()
        alloc = next(a for a in data["allocations"] if a["carrier"]["id"] == self.pt.id)
        self.assertEqual({k: v for k, v in alloc["carrier_rating"].items() if k != "criteria"}, {"average": 3.0, "count": 1})
