"""Спори за рейсом (ОП-3): хто й коли відкриває, рішення оператора в адмінці, заморожений резерв."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditEntry
from billing import services as billing
from trips.models import Dispute, Trip, TripEvent

AGRO = "logist@agro-shid.example"        # замовник 1042
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/06–08
ZL = "dispatch@zernolog.example"         # перевізник 1042, але не цих рейсів
NYVA = "agronom@nyva.example"            # відправник 1042
TERMINAL = "terminal@chzt.example"       # одержувач 1042
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний

S = Trip.Status


@override_settings(PLATFORM_COMMISSION_PERCENT="3")
class DisputeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.in_transit = Trip.objects.get(ttn_number="1042/07")
        cls.delivered = Trip.objects.get(ttn_number="1042/01")
        cls.loading = Trip.objects.get(ttn_number="1042/09")
        cls.planned = Trip.objects.get(ttn_number="1042/10")
        cls.operator = get_user_model().objects.create_superuser(email="operator@shliakh.example", password="x")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def open(self, trip, reason="shortage", description="Недостача 0,4 т понад норму", **extra):
        return self.client.post(reverse("api:trip-dispute", args=[trip.id]),
                                {"reason": reason, "description": description, **extra},
                                content_type="application/json")

    def detail(self, trip):
        return self.client.get(reverse("api:trip-detail", args=[trip.id])).json()

    def test_every_participant_can_open(self):
        for email, role in [(AGRO, "customer"), (PT, "carrier"), (NYVA, "shipper"), (TERMINAL, "consignee")]:
            with self.subTest(email=email):
                Dispute.objects.all().delete()
                Trip.objects.filter(pk=self.in_transit.pk).update(status=S.IN_TRANSIT)
                self.login(email)
                self.assertTrue(self.detail(self.in_transit)["can_open_dispute"])
                r = self.open(self.in_transit)
                self.assertEqual(r.status_code, 200, r.content)
                data = r.json()
                self.assertEqual(data["status"], "dispute")
                self.assertFalse(data["can_open_dispute"])
                self.assertEqual(data["disputes"][0]["opened_role"], role)
                self.assertEqual(data["disputes"][0]["state"], "open")

    def test_opening_writes_journal_and_audit(self):
        self.login(TERMINAL)
        self.open(self.delivered, "damage", "Пломба №2 пошкоджена, мішки підмочені")
        d = Dispute.objects.get(trip=self.delivered)
        self.assertEqual(d.previous_status, S.DELIVERED)
        self.assertEqual(d.opened_company, self.delivered.order.consignee)
        self.assertTrue(TripEvent.objects.filter(trip=self.delivered, status=S.DISPUTE).exists())
        self.assertTrue(AuditEntry.objects.filter(action="dispute_opened", object_id=str(d.pk)).exists())

    def test_not_before_loading_or_after_cancel(self):
        self.login(AGRO)
        self.assertFalse(self.detail(self.planned)["can_open_dispute"])
        r = self.open(self.planned)
        self.assertEqual(r.status_code, 400)
        self.assertIn("на завантаженні", r.json()["detail"])
        Trip.objects.filter(pk=self.planned.pk).update(status=S.CANCELLED)
        self.assertEqual(self.open(self.planned).status_code, 400)
        self.assertFalse(Dispute.objects.exists())

    def test_can_open_while_loading_and_status_returns(self):
        """Рішення 28.12: простій на елеваторі — спір ще під час завантаження."""
        self.login(ZL)  # перевізник рейсу 1042/09, що зараз на завантаженні
        self.assertTrue(self.detail(self.loading)["can_open_dispute"])
        r = self.open(self.loading, "delay", "Простій на елеваторі понад 4 години")
        self.assertEqual(r.status_code, 200, r.content)
        d = Dispute.objects.get(trip=self.loading)
        self.assertEqual(d.previous_status, S.LOADING)
        self.assertEqual(d.opened_role, "carrier")
        self.admin_post(d, "resolved", "Простій підтверджено, компенсацію узгоджено.")
        self.assertEqual(Trip.objects.get(pk=self.loading.pk).status, S.LOADING)

    def test_stranger_gets_404(self):
        self.login(MLYN)
        self.assertEqual(self.open(self.in_transit).status_code, 404)
        self.login(ZL)  # перевізник того самого замовлення, але не цього рейсу
        self.assertEqual(self.open(self.in_transit).status_code, 404)
        self.assertFalse(Dispute.objects.exists())

    def test_reason_and_description_required(self):
        self.login(AGRO)
        self.assertEqual(self.open(self.in_transit, reason="weather").status_code, 400)
        self.assertEqual(self.open(self.in_transit, description="  ").status_code, 400)
        self.assertEqual(Trip.objects.get(pk=self.in_transit.pk).status, S.IN_TRANSIT)

    def test_second_dispute_forbidden(self):
        self.login(AGRO)
        self.assertEqual(self.open(self.in_transit).status_code, 200)
        self.login(PT)
        r = self.open(self.in_transit, "delay", "Простій на завантаженні 5 годин")
        self.assertEqual(r.status_code, 400)
        self.assertIn("уже відкрито спір", r.json()["detail"])
        self.assertEqual(Dispute.objects.filter(trip=self.in_transit).count(), 1)

    def test_all_participants_see_dispute_but_not_draft_resolution(self):
        self.login(TERMINAL)
        self.open(self.in_transit)
        Dispute.objects.update(resolution="чернетка оператора")
        for email in (AGRO, PT, NYVA):
            self.login(email)
            d = self.detail(self.in_transit)["disputes"][0]
            self.assertEqual(d["reason_display"], "Недостача")
            self.assertEqual(d["resolution"], "")

    # --- адмінка оператора ---
    def admin_post(self, dispute, decision, resolution):
        self.client.force_login(self.operator)
        return self.client.post(reverse("admin:trips_dispute_change", args=[dispute.pk]),
                                {"decision": decision, "resolution": resolution})

    def test_admin_queue_and_page_open(self):
        self.login(TERMINAL)
        self.open(self.delivered)
        self.client.force_login(self.operator)
        r = self.client.get(reverse("admin:trips_dispute_changelist"))
        self.assertContains(r, "1042/01")
        d = Dispute.objects.get()
        r = self.client.get(reverse("admin:trips_dispute_change", args=[d.pk]))
        self.assertContains(r, "недостача")
        self.assertContains(r, reverse("admin:trips_trip_change", args=[self.delivered.pk]))
        # вирішений спір зникає з черги за замовчуванням
        Dispute.objects.update(state=Dispute.State.RESOLVED)
        r = self.client.get(reverse("admin:trips_dispute_changelist"))
        self.assertNotContains(r, "1042/01")

    def test_resolution_requires_text_and_restores_status(self):
        self.login(NYVA)
        self.open(self.in_transit)
        d = Dispute.objects.get()
        r = self.admin_post(d, "resolved", "")
        self.assertEqual(r.status_code, 200)  # форма з помилкою
        self.assertEqual(Trip.objects.get(pk=self.in_transit.pk).status, S.DISPUTE)

        self.admin_post(d, "review", "")
        d.refresh_from_db()
        self.assertEqual(d.state, Dispute.State.REVIEW)

        r = self.admin_post(d, "resolved", "Недостача в межах норми, претензій немає.")
        self.assertEqual(r.status_code, 302)
        d.refresh_from_db()
        self.assertEqual(d.state, Dispute.State.RESOLVED)
        self.assertEqual(d.resolved_by, self.operator)
        self.assertIsNotNone(d.resolved_at)
        trip = Trip.objects.get(pk=self.in_transit.pk)
        self.assertEqual(trip.status, S.IN_TRANSIT)
        self.assertTrue(TripEvent.objects.filter(trip=trip, note__startswith="Спір вирішено").exists())
        self.assertTrue(AuditEntry.objects.filter(action="dispute_resolved", object_id=str(d.pk)).exists())

        self.login(AGRO)
        data = self.detail(trip)
        self.assertEqual(data["disputes"][0]["resolution"], "Недостача в межах норми, претензій немає.")
        self.assertTrue(data["can_open_dispute"])  # після рішення можна відкрити новий

    def test_reject_restores_status(self):
        self.login(TERMINAL)
        self.open(self.delivered)
        d = Dispute.objects.get()
        self.admin_post(d, "rejected", "Фото не підтверджують пошкодження.")
        d.refresh_from_db()
        self.assertEqual(d.state, Dispute.State.REJECTED)
        self.assertEqual(Trip.objects.get(pk=self.delivered.pk).status, S.DELIVERED)

    def test_operator_cannot_add_or_delete_disputes(self):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(reverse("admin:trips_dispute_add")).status_code, 403)

    # --- гроші ---
    def test_reserve_frozen_while_dispute_open(self):
        trip = self.delivered
        self.login(AGRO)
        self.client.post(reverse("api:trip-reserve", args=[trip.id]))
        self.login(TERMINAL)
        self.client.post(reverse("api:trip-step", args=[trip.id, "sign"]))
        trip.refresh_from_db()
        self.assertEqual(billing.status(trip)[0], billing.PAID)

        Trip.objects.filter(pk=trip.pk).update(signed_consignee_at=None)
        self.open(trip, "damage", "Пошкоджено тент і частину вантажу")
        trip.refresh_from_db()
        code, paid_at = billing.status(trip)
        self.assertEqual(code, billing.DISPUTE)
        self.assertIsNone(paid_at)
        self.assertEqual(billing.STATUS_DISPLAY[code], "Спір — резерв заморожено")
        # навіть якщо підпис одержувача вже стоїть — не «Виплачено», доки спір відкрито
        Trip.objects.filter(pk=trip.pk).update(signed_consignee_at=trip.delivered_at)
        trip.refresh_from_db()
        self.assertEqual(billing.status(trip)[0], billing.DISPUTE)

        self.admin_post(Dispute.objects.get(), "resolved", "Пошкодження незначне.")
        trip.refresh_from_db()
        self.assertEqual(billing.status(trip)[0], billing.PAID)
