"""Спори за рейсом (ОП-3, рішення 29.12.2026): спір — позначка рейсу, а не статус; сума вимоги й
заморожування лише її; відповідь другої сторони; строки; рекомендаційне рішення оператора;
докази-файли; позначка «Інцидент»; позначка «тривога» в простої."""

import datetime
import importlib
import io
import shutil
import tempfile
from decimal import Decimal

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from billing import services as billing
from companies.models import Membership
from notifications.models import Notification
from trips import services as trip_services
from trips import tasks
from trips.models import Dispute, Trip, TripEvent

AGRO = "logist@agro-shid.example"        # замовник 1042
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/06–08
ZL = "dispatch@zernolog.example"         # перевізник 1042, але не цих рейсів (1042/09)
NYVA = "agronom@nyva.example"            # відправник 1042
TERMINAL = "terminal@chzt.example"       # одержувач 1042
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний

S = Trip.Status
D = Dispute.State
MEDIA = tempfile.mkdtemp(prefix="shliakh-disputes-")


def later(days):
    return timezone.now() + datetime.timedelta(days=days)


@override_settings(PLATFORM_FEE_PER_T="10", MEDIA_ROOT=MEDIA, MEDIA_SERVE="django",
                   DISPUTE_RESPONSE_DAYS=3, DISPUTE_ACCEPTANCE_DAYS=5,
                   SHORTAGE_DISPUTE_HOURS=24 * 3650)  # демо-рейси доставлено давно; строк — test_shortage_deadline
class DisputeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.in_transit = Trip.objects.get(allocation__order__number=1042, seq=7)
        cls.delivered = Trip.objects.get(allocation__order__number=1042, seq=1)
        cls.loading = Trip.objects.get(allocation__order__number=1042, seq=9)
        cls.planned = Trip.objects.get(allocation__order__number=1042, seq=10)
        cls.operator = get_user_model().objects.create_superuser(email="operator@shliakh.example", password="x")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def open(self, trip, reason="shortage", description="Недостача 0,4 т понад норму", **extra):
        return self.client.post(reverse("api:trip-dispute", args=[trip.id]),
                                {"reason": reason, "description": description, **extra},
                                content_type="application/json")

    def detail(self, trip):
        return self.client.get(reverse("api:trip-detail", args=[trip.id])).json()

    def post(self, name, pk, data=None):
        return self.client.post(reverse(name, args=[pk]), data or {}, content_type="application/json")

    # --- позначка, а не статус ---
    def test_every_participant_can_open_and_status_stays(self):
        for email, role in [(AGRO, "customer"), (PT, "carrier"), (NYVA, "shipper"), (TERMINAL, "consignee")]:
            with self.subTest(email=email):
                Dispute.objects.all().delete()
                trip_services.refresh_dispute_flag(self.in_transit.pk)
                self.login(email)
                self.assertTrue(self.detail(self.in_transit)["can_open_dispute"])
                r = self.open(self.in_transit)
                self.assertEqual(r.status_code, 200, r.content)
                data = r.json()
                self.assertEqual(data["status"], "in_transit")  # рейс не зупиняється
                self.assertEqual(data["disputes_open"], 1)
                self.assertEqual(data["disputes"][0]["opened_role"], role)
                self.assertEqual(data["disputes"][0]["state"], "open")
                self.assertNotIn("shortage", [x["value"] for x in data["dispute_reasons"]])

    def test_trip_steps_continue_during_dispute(self):
        """Рішення 29.12: спір на завантаженні (простій) не блокує «Завантажено» й приймання."""
        self.login(ZL)
        self.assertEqual(self.open(self.loading, "idle", "Простій на елеваторі понад 4 години").status_code, 200)
        for step, body in [("load", {"weight": "24,9", "ticket": "Т-1"}), ("arrive_unloading", {}),
                           ("deliver", {"weight": "24,8", "ticket": "Т-2"})]:
            r = self.client.post(reverse("api:trip-step", args=[self.loading.id, step]), body,
                                 content_type="application/json")
            self.assertEqual(r.status_code, 200, (step, r.content))
        trip = Trip.objects.get(pk=self.loading.pk)
        self.assertEqual(trip.status, S.DELIVERED)
        self.assertEqual(trip.open_disputes, 1)

    def test_opening_writes_journal_and_audit(self):
        self.login(TERMINAL)
        self.open(self.delivered, "damage", "Пломба №2 пошкоджена, мішки підмочені")
        d = Dispute.objects.get(trip=self.delivered)
        self.assertEqual(d.opened_company, self.delivered.order.consignee)
        self.assertEqual(d.respondent_company, self.delivered.allocation.carrier)
        self.assertAlmostEqual((d.response_due_at - d.created_at).total_seconds(), 3 * 86400, delta=5)
        self.assertTrue(TripEvent.objects.filter(trip=self.delivered, kind=TripEvent.Kind.DISPUTE).exists())
        self.assertFalse(TripEvent.objects.filter(trip=self.delivered, status="dispute").exists())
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

    def test_stranger_gets_404(self):
        self.login(MLYN)
        self.assertEqual(self.open(self.in_transit).status_code, 404)
        self.login(ZL)
        self.assertEqual(self.open(self.in_transit).status_code, 404)
        self.assertFalse(Dispute.objects.exists())

    def test_reason_description_and_claim_validated(self):
        self.login(AGRO)
        self.assertEqual(self.open(self.in_transit, reason="weather").status_code, 400)
        self.assertEqual(self.open(self.in_transit, description="  ").status_code, 400)
        self.assertEqual(self.open(self.in_transit, claim_amount="багато").status_code, 400)
        self.assertEqual(self.open(self.in_transit, claim_amount="-5").status_code, 400)
        self.assertFalse(Dispute.objects.exists())

    def test_same_reason_twice_forbidden_other_reason_allowed(self):
        self.login(AGRO)
        self.assertEqual(self.open(self.in_transit).status_code, 200)
        self.login(PT)
        r = self.open(self.in_transit)
        self.assertEqual(r.status_code, 400)
        self.assertIn("уже відкрито спір", r.json()["detail"])
        r = self.open(self.in_transit, "idle", "Простій на завантаженні 5 годин", claim_amount="900")
        self.assertEqual(r.status_code, 200, r.content)
        trip = Trip.objects.get(pk=self.in_transit.pk)
        self.assertEqual(trip.open_disputes, 2)
        self.assertEqual(trip.disputed_amount, Decimal("900"))

    def test_draft_resolution_hidden(self):
        self.login(TERMINAL)
        self.open(self.in_transit)
        Dispute.objects.update(resolution="чернетка оператора")
        for email in (AGRO, PT, NYVA):
            self.login(email)
            self.assertEqual(self.detail(self.in_transit)["disputes"][0]["resolution"], "")

    # --- сума вимоги ---
    def test_claim_computed_for_shortage_and_idle(self):
        trip = self.delivered
        o = trip.order
        Trip.objects.filter(pk=trip.pk).update(loaded_t=Decimal("25.40"), unloaded_t=Decimal("25.08"))
        type(o).objects.filter(pk=o.pk).update(cargo_price_per_t=Decimal("8000"))
        self.login(TERMINAL)
        self.open(trip, "shortage", "Недостача 320 кг")
        d = Dispute.objects.get(reason="shortage")
        # 0,32 − 25,40 × 0,5 % = 0,193 т × 8 000 = 1 544 грн (формула 4.2)
        self.assertEqual(d.claim_amount, Decimal("1544.00"))
        self.assertTrue(d.claim_computed)

        trip.refresh_from_db()
        expected = trip_services.idle_time(trip)["amount"]
        self.login(PT)
        self.open(trip, "idle", "Простій на точках")
        idle = Dispute.objects.get(reason="idle")
        self.assertEqual(idle.claim_amount, expected or None)

    def test_claim_entered_wins_and_dispatcher_cannot_enter_sum(self):
        # у перевізника з'являється колега-логіст: диспетчер більше не «компанія з однієї людини»
        carrier = self.in_transit.allocation.carrier
        logist = get_user_model().objects.create_user(email="logist@pivdentrans.example", password="x")
        Membership.objects.create(user=logist, company=carrier, position=Membership.Position.LOGIST)
        self.login(PT)
        r = self.open(self.in_transit, "idle", "Простій 5 годин", claim_amount="1500")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.open(self.in_transit, "idle", "Простій 5 годин").status_code, 200)
        Dispute.objects.all().delete()
        self.client.force_login(logist)
        self.assertEqual(self.open(self.in_transit, "idle", "Простій 5 годин", claim_amount="1 500,50").status_code,
                         200)
        self.assertEqual(Dispute.objects.get().claim_amount, Decimal("1500.50"))
        self.assertFalse(Dispute.objects.get().claim_computed)

    # --- гроші: заморожено лише суму вимоги ---
    def test_only_claim_frozen_not_whole_reserve(self):
        trip = self.delivered
        self.login(AGRO)
        self.assertEqual(self.client.post(reverse("api:trip-reserve", args=[trip.id])).status_code, 200)
        self.login(TERMINAL)
        self.client.post(reverse("api:trip-step", args=[trip.id, "sign"]))
        trip.refresh_from_db()
        self.assertEqual(billing.status(trip)[0], billing.PAID)

        self.open(trip, "damage", "Пошкоджено тент і частину вантажу", claim_amount="1900")
        trip.refresh_from_db()
        self.assertEqual(billing.status(trip)[0], billing.DISPUTE)
        self.assertEqual(billing.frozen(trip), Decimal("1900.00"))
        self.assertEqual(billing.status_display(trip), "Спір — заморожено 1 900,00 грн")

        self.login(AGRO)
        data = self.client.get(reverse("api:finance")).json()["customer"]
        row = next(r for r in data["rows"] if r["id"] == trip.id)
        self.assertEqual(Decimal(str(row["frozen"])), Decimal("1900.00"))
        self.assertEqual(Decimal(str(data["totals"]["frozen"])), Decimal("1900.00"))
        self.assertEqual(Decimal(str(self.detail(trip)["disputed_amount"])), Decimal("1900.00"))

        # вимога більша за резерв — заморожено не більше резерву
        Trip.objects.filter(pk=trip.pk).update(disputed_amount=Decimal("99999999"))
        trip.refresh_from_db()
        self.assertEqual(billing.frozen(trip), trip.payment.reserved_amount)

        # друга сторона погодилась — спір закрито, «Виплачено»
        self.login(PT)
        self.assertEqual(self.post("api:dispute-respond", Dispute.objects.get().pk, {"agree": True}).status_code, 200)
        trip.refresh_from_db()
        self.assertEqual(billing.status(trip)[0], billing.PAID)

    def test_amounts_hidden_from_parties_without_money(self):
        self.login(TERMINAL)
        self.open(self.in_transit, "damage", "Мішки підмочені", claim_amount="700")
        self.login(NYVA)  # відправник суми не бачить
        d = self.detail(self.in_transit)
        self.assertIsNone(d["disputes"][0]["claim_amount"])
        self.assertIsNone(d["disputed_amount"])
        self.login(TERMINAL)  # той, хто заявив, — бачить
        self.assertEqual(Decimal(str(self.detail(self.in_transit)["disputes"][0]["claim_amount"])), Decimal("700"))

    # --- відповідь другої сторони ---
    def test_respond_agree_settles(self):
        self.login(TERMINAL)
        self.open(self.delivered, "damage", "Пошкодження", claim_amount="500")
        d = Dispute.objects.get()
        self.login(AGRO)  # замовник — не друга сторона для вимоги одержувача (відповідає перевізник)
        self.assertEqual(self.post("api:dispute-respond", d.pk, {"agree": True}).status_code, 403)
        self.login(PT)
        self.assertTrue(self.detail(self.delivered)["disputes"][0]["actions"]["respond"])
        Notification.objects.all().delete()
        r = self.post("api:dispute-respond", d.pk, {"agree": True})
        self.assertEqual(r.status_code, 200, r.content)
        d.refresh_from_db()
        self.assertEqual(d.state, D.SETTLED)
        self.assertEqual(d.decision_amount, Decimal("500"))
        self.assertIsNotNone(d.resolved_at)
        self.assertEqual(Trip.objects.get(pk=self.delivered.pk).open_disputes, 0)
        self.assertTrue(Notification.objects.filter(user__email=TERMINAL, kind="dispute_decided").exists())
        self.assertEqual(self.post("api:dispute-respond", d.pk, {"agree": True}).status_code, 400)

    def test_respond_disagree_needs_text_and_goes_to_operator(self):
        self.login(PT)  # перевізник відкриває — відповідає замовник
        self.open(self.in_transit, "idle", "Простій 6 годин на елеваторі")
        d = Dispute.objects.get()
        self.assertEqual(d.respondent_role, "customer")
        self.login(AGRO)
        self.assertEqual(self.post("api:dispute-respond", d.pk, {"agree": False}).status_code, 400)
        r = self.post("api:dispute-respond", d.pk, {"agree": False, "text": "Машина приїхала не в свій слот"})
        self.assertEqual(r.status_code, 200, r.content)
        d.refresh_from_db()
        self.assertEqual((d.state, d.escalation_reason), (D.ESCALATED, "disagree"))
        self.assertEqual(Trip.objects.get(pk=self.in_transit.pk).open_disputes, 1)

    def test_dispatcher_cannot_agree_to_amount(self):
        carrier = self.in_transit.allocation.carrier
        logist = get_user_model().objects.create_user(email="logist@pivdentrans.example", password="x")
        Membership.objects.create(user=logist, company=carrier, position=Membership.Position.LOGIST)
        self.login(TERMINAL)
        self.open(self.in_transit, "damage", "Пошкодження", claim_amount="500")
        d = Dispute.objects.get()
        self.login(PT)
        self.assertFalse(self.detail(self.in_transit)["disputes"][0]["actions"]["respond"])
        self.assertEqual(self.post("api:dispute-respond", d.pk, {"agree": True}).status_code, 403)
        self.client.force_login(logist)
        self.assertEqual(self.post("api:dispute-respond", d.pk, {"agree": True}).status_code, 200)

    def test_manual_escalation(self):
        self.login(TERMINAL)
        self.open(self.in_transit)
        d = Dispute.objects.get()
        self.login(MLYN)
        self.assertEqual(self.post("api:dispute-escalate", d.pk).status_code, 404)
        self.login(TERMINAL)  # ініціатор може не чекати строку
        self.assertEqual(self.post("api:dispute-escalate", d.pk).status_code, 200)
        d.refresh_from_db()
        self.assertEqual((d.state, d.escalation_reason), (D.ESCALATED, "manual"))

    # --- строки ---
    def test_no_response_escalates_after_deadline(self):
        self.login(TERMINAL)
        self.open(self.in_transit)
        d = Dispute.objects.get()
        self.assertEqual(trip_services.escalate_overdue_disputes(later(2)), 0)
        self.assertEqual(trip_services.escalate_overdue_disputes(later(4)), 1)
        d.refresh_from_db()
        self.assertEqual((d.state, d.escalation_reason), (D.ESCALATED, "no_response"))
        self.assertEqual(trip_services.escalate_overdue_disputes(later(5)), 0)  # повторно — без змін

    @override_settings(DISPUTE_RESPONSE_DAYS=1)
    def test_response_days_setting(self):
        self.login(TERMINAL)
        self.open(self.in_transit)
        self.assertEqual(trip_services.escalate_overdue_disputes(later(1.1)), 1)

    def test_command_and_celery_task_run_same_checks(self):
        self.login(TERMINAL)
        self.open(self.in_transit)
        Dispute.objects.update(response_due_at=later(-1))
        out = io.StringIO()
        call_command("dispute_deadlines", stdout=out)
        self.assertIn("Передано оператору (немає відповіді): 1", out.getvalue())
        self.assertEqual(Dispute.objects.get().state, D.ESCALATED)
        trip_services.resolve_dispute(Dispute.objects.get(), "Задовольнити", self.operator)
        Dispute.objects.update(acceptance_due_at=later(-1))
        self.assertEqual(tasks.expire_disputes(), {"escalated": 0, "accepted": 1})
        self.assertEqual(tasks.expire_disputes.name, "trips.tasks.expire_disputes")
        self.assertEqual(Dispute.objects.get().state, D.RESOLVED)

    # --- оператор і прийняття рішення ---
    def admin_post(self, dispute, decision, resolution, amount=""):
        self.client.force_login(self.operator)
        return self.client.post(reverse("admin:trips_dispute_change", args=[dispute.pk]),
                                {"decision": decision, "resolution": resolution, "decision_amount": amount})

    def test_admin_queue_and_page_open(self):
        self.login(TERMINAL)
        self.open(self.delivered)
        self.client.force_login(self.operator)
        # чекає відповіді сторони — у черзі оператора за замовчуванням не видно
        self.assertNotContains(self.client.get(reverse("admin:trips_dispute_changelist")), Trip.objects.get(allocation__order__number=1042, seq=1).ttn_number)
        r = self.client.get(reverse("admin:trips_dispute_changelist") + "?state=active")
        self.assertContains(r, Trip.objects.get(allocation__order__number=1042, seq=1).ttn_number)
        Dispute.objects.update(state=D.ESCALATED)
        self.assertContains(self.client.get(reverse("admin:trips_dispute_changelist")), Trip.objects.get(allocation__order__number=1042, seq=1).ttn_number)
        d = Dispute.objects.get()
        r = self.client.get(reverse("admin:trips_dispute_change", args=[d.pk]))
        self.assertContains(r, "недостача")
        self.assertContains(r, reverse("admin:trips_trip_change", args=[self.delivered.pk]))

    def test_operator_decision_is_recommendation_both_accept(self):
        self.login(NYVA)
        self.open(self.in_transit, "damage", "Тент порваний")
        d = Dispute.objects.get()
        self.assertEqual(self.admin_post(d, "resolved", "").status_code, 200)  # текст обов'язковий
        self.admin_post(d, "review", "")
        d.refresh_from_db()
        self.assertEqual(d.state, D.REVIEW)
        r = self.admin_post(d, "resolved", "Пошкодження підтверджено фото.", "1200")
        self.assertEqual(r.status_code, 302)
        d.refresh_from_db()
        self.assertEqual((d.state, d.decision_amount, d.resolved_by), (D.DECIDED, Decimal("1200"), self.operator))
        self.assertAlmostEqual((d.acceptance_due_at - d.decided_at).total_seconds(), 5 * 86400, delta=5)
        self.assertEqual(Trip.objects.get(pk=self.in_transit.pk).open_disputes, 1)
        self.assertTrue(AuditEntry.objects.filter(action="dispute_resolved", object_id=str(d.pk)).exists())

        self.login(NYVA)  # відправник — не сторона договору
        self.assertEqual(self.post("api:dispute-accept", d.pk).status_code, 403)
        self.login(AGRO)
        data = self.detail(self.in_transit)["disputes"][0]
        self.assertEqual(data["resolution"], "Пошкодження підтверджено фото.")
        self.assertTrue(data["actions"]["accept"])
        self.assertEqual(self.post("api:dispute-accept", d.pk).status_code, 200)
        self.assertEqual(self.post("api:dispute-accept", d.pk).status_code, 400)  # двічі не можна
        d.refresh_from_db()
        self.assertEqual(d.state, D.DECIDED)
        self.login(PT)
        self.assertEqual(self.post("api:dispute-accept", d.pk).status_code, 200)
        d.refresh_from_db()
        self.assertEqual(d.state, D.RESOLVED)
        self.assertEqual(Trip.objects.get(pk=self.in_transit.pk).open_disputes, 0)

    def test_objection_closes_as_not_accepted(self):
        self.login(TERMINAL)
        self.open(self.delivered)
        d = Dispute.objects.get()
        trip_services.resolve_dispute(d, "Недостача понад норму, компенсувати.", self.operator, amount="800")
        self.login(PT)
        self.assertEqual(self.post("api:dispute-object", d.pk, {"text": ""}).status_code, 400)
        r = self.post("api:dispute-object", d.pk, {"text": "Ваги одержувача не повірені"})
        self.assertEqual(r.status_code, 200, r.content)
        d.refresh_from_db()
        self.assertEqual(d.state, D.OBJECTED)
        self.assertEqual(d.objected_company, self.delivered.allocation.carrier)
        self.assertEqual(Trip.objects.get(pk=self.delivered.pk).open_disputes, 0)

    def test_silence_means_accepted_reject_decision(self):
        self.login(TERMINAL)
        self.open(self.delivered)
        d = Dispute.objects.get()
        self.admin_post(d, "rejected", "Фото не підтверджують пошкодження.")
        d.refresh_from_db()
        self.assertEqual((d.state, d.decision_rejects, d.decision_amount), (D.DECIDED, True, Decimal("0")))
        self.assertEqual(trip_services.accept_overdue_decisions(later(4)), 0)
        self.assertEqual(trip_services.accept_overdue_decisions(later(6)), 1)
        d.refresh_from_db()
        self.assertEqual(d.state, D.REJECTED)
        self.assertEqual(Trip.objects.get(pk=self.delivered.pk).status, S.DELIVERED)
        self.login(AGRO)
        self.assertTrue(self.detail(self.delivered)["can_open_dispute"])  # можна відкрити новий

    def test_operator_cannot_add_disputes(self):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(reverse("admin:trips_dispute_add")).status_code, 403)

    # --- докази ---
    def test_evidence_files_upload_and_access(self):
        self.login(TERMINAL)
        photo = SimpleUploadedFile("plomba.jpg", b"\xff\xd8\xff demo", content_type="image/jpeg")
        r = self.client.post(reverse("api:trip-dispute", args=[self.delivered.id]),
                             {"reason": "damage", "description": "Пломба зірвана", "files": [photo]})
        self.assertEqual(r.status_code, 200, r.content)
        att = r.json()["disputes"][0]["attachments"]
        self.assertEqual(att[0]["name"], "plomba.jpg")
        self.login(PT)
        self.assertEqual(self.client.get(att[0]["url"]).status_code, 200)
        self.login(MLYN)
        self.assertEqual(self.client.get(att[0]["url"]).status_code, 404)

        self.login(PT)  # друга сторона додає свій доказ у відповіді
        d = Dispute.objects.get()
        bad = SimpleUploadedFile("x.html", b"<script>", content_type="image/png")
        r = self.client.post(reverse("api:dispute-respond", args=[d.pk]),
                             {"agree": "false", "text": "Пломба ціла на фото", "files": [bad]})
        self.assertEqual(r.status_code, 400)
        pdf = SimpleUploadedFile("akt.pdf", b"%PDF-1.4", content_type="application/pdf")
        r = self.client.post(reverse("api:dispute-respond", args=[d.pk]),
                             {"agree": "false", "text": "Пломба ціла на фото", "files": [pdf]})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(d.attachments.count(), 2)

    # --- списки, фільтри, CSV ---
    def test_list_filter_counts_and_csv(self):
        self.login(TERMINAL)
        self.open(self.in_transit)
        self.login(AGRO)
        r = self.client.get(reverse("api:trip-list") + "?dispute=1&limit=50").json()
        self.assertEqual([t["ttn_number"] for t in r["results"]], [Trip.objects.get(allocation__order__number=1042, seq=7).ttn_number])
        self.assertEqual(r["flag_counts"]["dispute"], 1)
        self.assertEqual(r["results"][0]["disputes_open"], 1)
        r = self.client.get(reverse("api:trip-list") + "?limit=50").json()
        self.assertEqual(r["flag_counts"]["dispute"], 1)
        self.assertNotIn("dispute", r["status_counts"])
        resp = self.client.get("/api/reports/trips/?dispute=1&format=csv")
        csv = b"".join(resp.streaming_content if resp.streaming else [resp.content]).decode("utf-8-sig")
        self.assertIn("Відкриті спори", csv.splitlines()[0])
        self.assertEqual(len(csv.strip().splitlines()), 2)


@override_settings(PLATFORM_COMMISSION_PERCENT="3")
class IncidentAndAlertTests(TestCase):
    """Позначка «Інцидент» (ДТП, поломка) з паузою ETA і позначка «тривога» в простої (ПС-17)."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.get(allocation__order__number=1042, seq=7)  # у дорозі, перевізник ПТ

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def driver_url(self, step):
        self.login(PT)
        token = self.client.post(reverse("api:driver-invite", args=[self.trip.driver_id])).json()["path"][3:]
        self.client.logout()
        return reverse("api:driver-step", args=[token, self.trip.id, step])

    def test_accident_pauses_eta_until_dispatcher_clears(self):
        Trip.objects.filter(pk=self.trip.pk).update(eta_unloading_at=timezone.now() + datetime.timedelta(hours=3))
        r = self.client.post(self.driver_url("incident"), {"kind": "accident", "note": "Зіткнення на трасі"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIsNone(r.json()["eta"])
        trip = Trip.objects.get(pk=self.trip.pk)
        self.assertIsNotNone(trip.incident_since)
        self.assertIn("ДТП", trip.incident_note)
        self.assertEqual(trip.status, S.IN_TRANSIT)

        self.login(AGRO)
        data = self.client.get(reverse("api:trip-detail", args=[trip.id])).json()
        self.assertIsNone(data["eta"])
        self.assertIsNotNone(data["incident"]["since"])
        self.assertFalse(data["can_clear_incident"])
        self.assertEqual(self.client.post(reverse("api:trip-incident-clear", args=[trip.id])).status_code, 403)
        self.assertEqual(self.client.get(reverse("api:trip-list") + "?incident=1&limit=5").json()["count"], 1)

        old_eta = trip.eta_unloading_at
        Trip.objects.filter(pk=trip.pk).update(incident_since=timezone.now() - datetime.timedelta(hours=2))
        self.login(PT)
        Notification.objects.all().delete()
        r = self.client.post(reverse("api:trip-incident-clear", args=[trip.id]), {"note": "Машина на ходу"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        trip.refresh_from_db()
        self.assertIsNone(trip.incident_since)
        self.assertGreaterEqual(trip.eta_unloading_at - old_eta, datetime.timedelta(hours=1, minutes=59))
        self.assertTrue(trip.events.filter(note__startswith="Інцидент знято").exists())
        self.assertTrue(Notification.objects.filter(user__email=AGRO, kind="incident").exists())
        self.assertEqual(self.client.post(reverse("api:trip-incident-clear", args=[trip.id])).status_code, 400)

    def test_other_problems_do_not_set_incident_and_delivery_clears_it(self):
        self.client.post(self.driver_url("incident"), {"kind": "unloading_issue", "note": "Черга"})
        self.assertIsNone(Trip.objects.get(pk=self.trip.pk).incident_since)
        trip_services.report_incident(self.trip, TripEvent.Kind.BREAKDOWN, "Колесо")
        trip_services.arrive_unloading(Trip.objects.get(pk=self.trip.pk))
        trip_services.deliver(Trip.objects.get(pk=self.trip.pk), Decimal("24.5"), notify_parties=False)
        self.assertIsNone(Trip.objects.get(pk=self.trip.pk).incident_since)

    def test_air_alert_marked_in_idle(self):
        trip = Trip.objects.get(allocation__order__number=1042, seq=9)  # на завантаженні
        self.login(ZL)
        token = self.client.post(reverse("api:driver-invite", args=[trip.driver_id])).json()["path"][3:]
        self.client.logout()
        r = self.client.post(reverse("api:driver-step", args=[token, trip.id, "delay"]),
                             {"minutes": 60, "reason": "Повітряна тривога, елеватор зупинив приймання",
                              "air_alert": "true"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(TripEvent.objects.get(trip=trip, kind=TripEvent.Kind.DELAY).air_alert)
        self.login(ZL)
        idle = self.client.get(reverse("api:trip-detail", args=[trip.id])).json()["idle"]
        self.assertTrue(idle["loading"]["air_alert"])
        self.assertTrue(idle["air_alert"])
        self.assertFalse(trip_services.idle_time(trip)["air_alert"])  # без запиту позначок — без зайвого запиту


class DisputeMigrationRuleTests(TestCase):
    """Правило міграції 0009: рейс зі старим статусом «Спір» отримує статус за своїми кроками."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())

    def test_status_restored_by_steps(self):
        mig = importlib.import_module("trips.migrations.0009_disputes_flag_data")
        expected = {}
        for seq in (1, 7, 9):
            t = Trip.objects.get(allocation__order__number=1042, seq=seq)
            expected[seq] = t.status
            Trip.objects.filter(pk=t.pk).update(status="dispute")
        t = Trip.objects.get(allocation__order__number=1042, seq=7)
        Dispute.objects.create(trip=t, opened_company=t.order.customer, opened_role="customer", reason="delay",
                               description="Старий спір", state="open")
        TripEvent.objects.create(trip=t, kind="status", status="dispute", at=timezone.now(), note="Відкрито спір")
        mig.forwards(django_apps, None)
        for seq, status in expected.items():
            self.assertEqual(Trip.objects.get(allocation__order__number=1042, seq=seq).status, status, seq)
        d = Dispute.objects.get()
        self.assertEqual((d.reason, d.state), ("idle", "escalated"))
        self.assertEqual(Trip.objects.get(pk=t.pk).open_disputes, 1)
        self.assertFalse(TripEvent.objects.filter(status="dispute").exists())
