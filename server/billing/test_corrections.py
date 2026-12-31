"""Коригування до рахунків (хвиля 6): суми й ПДВ, ланцюжок «було → стало», нумерація без гонок, правило
«коригування чи компенсація», права (чуже не видно, диспетчер без сум), свій транспорт без коригувань.

Тут — коригування до старих рахунків на фрахт за рейс (історичні документи, створюються legacy_testing) і до
рахунків на послуги платформи. Коригування до рахунку й акта на фрахт з вибраних ТТН — test_freight_bills.py."""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from companies.models import Company, Membership
from notifications.models import Notification
from orders.models import Order
from trips import compensation as comp
from trips import services as trip_services
from trips.models import Compensation, Dispute, Trip

from . import corrections, invoices, services
from .legacy_testing import issue_legacy_freight_invoice
from .models import CorrectionCounter, Invoice, InvoiceCorrection

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/01…05 (компанія з однієї людини)
DK = "dispatch@dnipro-cargo.example"     # чужий перевізник
TERMINAL = "terminal@chzt.example"       # одержувач
C = Compensation
P = Membership.Position
User = get_user_model()


def quiet(name):
    call_command(name, stdout=io.StringIO())


@override_settings(PLATFORM_FEE_PER_T="10", DISPUTE_ACCEPTANCE_DAYS=5, SHORTAGE_DISPUTE_HOURS=24 * 3650)
class CorrectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        quiet("load_demo_trips")
        cls.operator = User.objects.create_superuser(email="op@shliakh.example", password="x")

    def setUp(self):
        self.trip = self.fresh(Trip.objects.get(allocation__order__number=1042, seq=1))
        self.customer, self.carrier = self.trip.order.customer, self.trip.carrier
        issue_legacy_freight_invoice(self.trip)  # старий рахунок на фрахт за рейс

    def fresh(self, trip):
        return Trip.objects.select_related("allocation__order").get(pk=trip.pk)

    def inv(self, kind, trip=None):
        return Invoice.objects.get(trip=trip or self.trip, kind=kind)

    def login(self, who):
        self.client.force_login(who if isinstance(who, User) else User.objects.get(email=who))

    def colleague(self, email, company, position):
        user = User.objects.create_user(email=email, password="x", first_name="Колега", last_name=position)
        Membership.objects.create(user=user, company=company, position=position)
        return user

    def fix(self, unloaded, loaded=None, trip=None, **kw):
        return corrections.correct_weight(trip or self.trip, unloaded_t=Decimal(unloaded),
                                          loaded_t=Decimal(loaded) if loaded else None, ticket="Т-77",
                                          reason="Помилка в талоні", user=self.operator, **kw)

    # --- суми, ПДВ, ланцюжок -------------------------------------------------------------------

    def test_weight_fix_corrects_freight_and_platform_fee(self):
        freight, fee = self.inv("freight"), self.inv("commission")
        new_weight = self.trip.unloaded_t - Decimal("0.5")
        fixed = self.fix(new_weight)
        self.assertEqual(fixed.old_unloaded_t, self.trip.unloaded_t)
        trip = self.fresh(self.trip)
        self.assertEqual(trip.unloaded_t, new_weight)
        f = InvoiceCorrection.objects.get(invoice=freight)
        weight = comp.freight_weight(trip)
        self.assertEqual(f.before_total, freight.total)  # рахунок не змінився — «було» з рахунку
        self.assertEqual(f.after_total, freight.total - freight.quantity * freight.price + services.money(freight.price * weight))
        self.assertEqual(f.difference, f.after_total - f.before_total)
        self.assertLess(f.difference, 0)
        self.assertEqual(f.reason, InvoiceCorrection.Reason.WEIGHT)
        self.assertEqual(f.weight_correction, fixed)
        self.assertIn("Т-77", f.basis)
        c = InvoiceCorrection.objects.get(invoice=fee)
        self.assertEqual(c.difference, services.money(Decimal("-0.5") * fee.price))  # тонни × ставка з рахунку
        self.assertIsNone(c.issuer)
        # рахунки не переписано
        self.assertEqual(self.inv("freight").total, freight.total)
        self.assertEqual(self.inv("commission").total, fee.total)
        # повторна звірка без змін — нічого нового
        self.assertEqual(corrections.sync(trip, InvoiceCorrection.Reason.OTHER, "перевірка"), [])

    def test_corrections_in_reconciliation(self):
        """Зведення хвилі 6: коригування видно в акті звірки з контрагентом і з платформою."""
        from billing import reconciliation

        self.fix(self.trip.unloaded_t - Decimal("0.5"))
        f = InvoiceCorrection.objects.get(invoice=self.inv("freight"))
        c = InvoiceCorrection.objects.get(invoice=self.inv("commission"))
        mine = [e for e in reconciliation.counterparty_entries(self.carrier, self.customer)[0] if e.kind == "correction"]
        theirs = [e for e in reconciliation.counterparty_entries(self.customer, self.carrier)[0] if e.kind == "correction"]
        self.assertEqual([(e.debit, e.credit) for e in mine], [(0, -f.difference)])  # перевізнику винні менше
        self.assertEqual([(e.debit, e.credit) for e in theirs], [(-f.difference, 0)])
        plat = [e for e in reconciliation.platform_entries(self.customer)[0] if e.kind == "correction"]
        self.assertEqual([(e.debit, e.credit) for e in plat], [(-c.difference, 0)])

    def test_chain_and_positive_difference(self):
        self.fix(self.trip.unloaded_t - Decimal("1"))
        first = InvoiceCorrection.objects.get(invoice__trip=self.trip, invoice__kind="freight")
        self.fix(self.trip.unloaded_t + Decimal("0.2"))  # повернули більше, ніж було
        second = InvoiceCorrection.objects.filter(invoice__trip=self.trip, invoice__kind="freight").latest("id")
        self.assertEqual(second.before_total, first.after_total)
        self.assertEqual(second.before_lines, first.after_lines)
        self.assertGreater(second.difference, 0)
        self.assertEqual(corrections.effective_total(self.inv("freight")), second.after_total)
        rows = corrections.document(second)["rows"]
        self.assertEqual(rows[0]["difference"], second.difference)
        self.assertEqual(rows[0]["before"]["total"] + rows[0]["difference"], rows[0]["after"]["total"])

    def test_vat_extracted_from_difference_with_sign(self):
        Company.objects.filter(pk=self.carrier.pk).update(is_vat_payer=True, vat_number="123456789012")
        Invoice.objects.filter(trip=self.trip).delete()
        invoices.issue_invoices(self.fresh(self.trip))
        issue_legacy_freight_invoice(self.trip)
        self.assertTrue(self.inv("freight").vat_payer)
        self.fix(self.trip.unloaded_t - Decimal("0.6"))
        f = InvoiceCorrection.objects.get(invoice__trip=self.trip, invoice__kind="freight")
        self.assertTrue(f.vat_payer)
        self.assertEqual(f.vat, -services.money(abs(f.difference) / 6))  # 20/120 від різниці, зі знаком
        self.assertTrue(f.issuer_details["vat_payer"])  # знімок реквізитів на момент коригування
        fee = InvoiceCorrection.objects.get(invoice__trip=self.trip, invoice__kind="commission")
        self.assertEqual(fee.vat, Decimal("0.00"))  # платформа не платник ПДВ

    def test_requisites_snapshot_at_correction_time(self):
        Company.objects.filter(pk=self.carrier.pk).update(iban="UA903052990000026007016402222")
        self.fix(self.trip.unloaded_t - Decimal("0.1"))
        f = InvoiceCorrection.objects.get(invoice__trip=self.trip, invoice__kind="freight")
        self.assertEqual(f.issuer_details["iban"], "UA903052990000026007016402222")
        Company.objects.filter(pk=self.carrier.pk).update(iban="UA000000000000000000000000000")
        self.login(AGRO)
        d = self.client.get(reverse("api:trip-correction", args=[self.trip.id, f.id])).json()
        self.assertEqual(d["issuer"]["iban"], "UA903052990000026007016402222")

    def test_weight_fix_rules(self):
        moving = Trip.objects.get(allocation__order__number=1042, seq=9)
        with self.assertRaises(ValidationError):
            self.fix("20", trip=moving)  # не доставлено
        with self.assertRaises(ValidationError):
            corrections.correct_weight(self.trip, ticket="", reason="x", unloaded_t=Decimal("1"))

    # --- нумерація -----------------------------------------------------------------------------

    def test_numbering_per_issuer_and_year_with_lock(self):
        year = timezone.localdate().year
        with CaptureQueriesContext(connection) as ctx:
            series, seq, number = corrections.next_number(self.carrier.pk, year)
        self.assertTrue(any("FOR UPDATE" in q["sql"] for q in ctx.captured_queries))  # як trips.TtnCounter
        self.assertEqual((series, seq, number), (f"c{self.carrier.pk}", 1, f"К-1/{year % 100:02d}"))
        self.assertEqual(corrections.next_number(self.carrier.pk, year)[1], 2)
        self.assertEqual(corrections.next_number(None, year)[:2], ("platform", 1))  # своя серія платформи
        self.assertEqual(corrections.next_number(self.carrier.pk, year + 1)[1], 1)  # новий рік — з 1
        self.assertEqual(CorrectionCounter.objects.get(series=f"c{self.carrier.pk}", year=year).last, 2)

    def test_numbers_sequential_across_trips(self):
        other = self.fresh(Trip.objects.get(allocation__order__number=1042, seq=2))
        issue_legacy_freight_invoice(other)
        self.fix(self.trip.unloaded_t - Decimal("0.1"))
        self.fix(other.unloaded_t - Decimal("0.1"), trip=other)
        seqs = list(InvoiceCorrection.objects.filter(issuer=self.carrier).order_by("seq").values_list("seq", flat=True))
        self.assertEqual(seqs, [1, 2])
        platform = list(InvoiceCorrection.objects.filter(issuer__isnull=True).order_by("seq")
                        .values_list("seq", flat=True))
        self.assertEqual(platform, [1, 2])

    # --- правило: коригування чи компенсація ---------------------------------------------------

    def open(self, reason, role, amount=None, trip=None):
        trip = trip or self.trip
        company = trip.order.customer if role == Dispute.Role.CUSTOMER else trip.carrier
        return trip_services.open_dispute(trip, company, role, reason, "Опис вимоги за рейсом", claim_amount=amount)

    def sign(self, c):
        comp.sign_settlement(c, "customer")
        return comp.sign_settlement(Compensation.objects.get(pk=c.pk), "carrier")

    def test_idle_act_signed_gives_correction_once(self):
        d = self.open(Dispute.Reason.IDLE, Dispute.Role.CARRIER, Decimal("700"))
        trip_services.respond_dispute(d, self.customer, agree=True)
        c = Compensation.objects.get(dispute=d)
        self.assertEqual(c.kind, C.Kind.IDLE)
        self.assertFalse(InvoiceCorrection.objects.filter(trip=self.trip).exists())  # акт ще не підписано
        self.assertEqual(comp.finance_info(self.fresh(self.trip))["idle_correction"], Decimal("700.00"))
        self.sign(c)
        corr = InvoiceCorrection.objects.get(trip=self.trip)
        self.assertEqual((corr.invoice.kind, corr.reason, corr.difference), ("freight", "idle", Decimal("700.00")))
        self.assertEqual((corr.compensation_id, corr.dispute_id), (c.pk, d.pk))
        self.assertIn(c.number, corr.basis)
        self.assertEqual(corr.after_lines[-1]["key"], f"idle_act:{c.pk}")
        # у «Фінансах» сума не двічі: компенсація більше не показує коригування простою
        self.assertEqual(comp.finance_info(self.fresh(self.trip))["idle_correction"], Decimal("0.00"))
        self.assertEqual(corrections.finance_info(self.fresh(self.trip), True)["topup"], Decimal("700.00"))

    def test_idle_decrease_signed_before_invoice(self):
        """Акт підписано ще до рахунку — коригування формується одразу після виставлення рахунку."""
        trip = self.fresh(Trip.objects.get(allocation__order__number=1042, seq=4))
        Invoice.objects.filter(trip=trip).delete()
        d = self.open(Dispute.Reason.IDLE, Dispute.Role.CUSTOMER, Decimal("99999"), trip=trip)
        trip_services.respond_dispute(d, trip.carrier, agree=True)
        c = Compensation.objects.get(dispute=d)
        self.sign(c)
        self.assertFalse(InvoiceCorrection.objects.filter(trip=trip).exists())
        invoices.issue_invoices(trip)
        issue_legacy_freight_invoice(trip)
        corr = InvoiceCorrection.objects.get(trip=trip)
        self.assertEqual(corr.difference, -c.amount)  # зменшення простою — не більше нарахованого
        invoices.issue_invoices(trip)
        self.assertEqual(InvoiceCorrection.objects.filter(trip=trip).count(), 1)

    def test_shortage_compensation_is_not_a_correction(self):
        """Недостача: акт врегулювання з утриманням — окремий документ; рахунок не коригується."""
        Order.objects.filter(pk=self.trip.order.pk).update(cargo_price_per_t=Decimal("8000"))
        Trip.objects.filter(pk=self.trip.pk).update(loaded_t=self.trip.unloaded_t + Decimal("0.5"))
        trip = self.fresh(self.trip)
        d = self.open(Dispute.Reason.SHORTAGE, Dispute.Role.CUSTOMER, trip=trip)
        trip_services.respond_dispute(d, self.carrier, agree=True)
        c = Compensation.objects.get(dispute=d)
        self.sign(c)
        self.assertEqual(Compensation.objects.get(pk=c.pk).state, C.State.SIGNED)
        self.assertFalse(InvoiceCorrection.objects.filter(trip=trip).exists())

    # --- права й сповіщення --------------------------------------------------------------------

    def test_access_and_dispatcher_without_sums(self):
        self.fix(self.trip.unloaded_t - Decimal("0.3"))
        f = InvoiceCorrection.objects.get(trip=self.trip, invoice__kind="freight")
        fee = InvoiceCorrection.objects.get(trip=self.trip, invoice__kind="commission")
        url = reverse("api:trip-corrections", args=[self.trip.id])
        self.login(AGRO)  # замовник — обидва
        r = self.client.get(url).json()
        self.assertEqual({i["kind"] for i in r["items"]}, {"freight", "commission"})
        self.assertEqual(Decimal(str(r["finance"]["refund"])), -(f.difference + fee.difference))
        self.assertEqual(self.client.get(reverse("api:trip-correction", args=[self.trip.id, fee.id])).status_code, 200)
        inv = self.client.get(reverse("api:trip-invoice", args=[self.trip.id, "freight"])).json()
        self.assertEqual([c["number"] for c in inv["corrections"]], [f.number])
        self.login(PT)  # перевізник — лише коригування до свого рахунку на фрахт
        r = self.client.get(url).json()
        self.assertEqual([i["kind"] for i in r["items"]], ["freight"])
        self.assertIsNone(r["finance"]["commission"])
        self.assertEqual(self.client.get(reverse("api:trip-correction", args=[self.trip.id, fee.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse("api:trip-correction", args=[self.trip.id, f.id])).status_code, 200)
        for email in (DK, TERMINAL):  # чужий перевізник і одержувач
            self.login(email)
            self.assertIn(self.client.get(reverse("api:trip-correction", args=[self.trip.id, f.id])).status_code,
                          (403, 404), email)
            items = self.client.get(url)
            self.assertTrue(items.status_code in (403, 404) or items.json()["items"] == [], email)
        dispatcher = self.colleague("disp@agro-shid.example", self.customer, P.DISPATCHER)
        self.login(dispatcher)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse("api:report", args=["corrections"])).status_code, 403)
        # сповіщення: диспетчеру — без суми, логісту — із сумою
        notes = Notification.objects.filter(kind=Notification.Kind.INVOICE_CORRECTION, company=self.customer)
        self.assertTrue(notes.filter(user=dispatcher).count() == 0 or
                        all("грн" not in n.text for n in notes.filter(user=dispatcher)))
        self.assertTrue(any("грн" in n.text for n in notes.filter(user__email=AGRO)))
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.INVOICE_CORRECTION,
                                                    company=self.carrier).exists())

    def test_dispatcher_notification_has_no_sum(self):
        dispatcher = self.colleague("disp2@agro-shid.example", self.customer, P.DISPATCHER)
        self.fix(self.trip.unloaded_t - Decimal("0.3"))
        mine = Notification.objects.filter(kind=Notification.Kind.INVOICE_CORRECTION, user=dispatcher)
        self.assertTrue(mine.exists())
        self.assertTrue(all("грн" not in n.text for n in mine))

    def test_audit_and_trip_log(self):
        from audit.models import AuditEntry

        self.fix(self.trip.unloaded_t - Decimal("0.3"))
        self.assertTrue(AuditEntry.objects.filter(action="invoice_correction").exists())
        self.assertTrue(AuditEntry.objects.filter(action="trip_weight_corrected").exists())
        self.assertTrue(self.trip.events.filter(note__startswith="Коригування № К-").exists())

    def test_finance_and_excel(self):
        self.fix(self.trip.unloaded_t - Decimal("0.3"))
        self.login(AGRO)
        data = self.client.get(reverse("api:finance")).json()
        row = next(r for r in data["customer"]["rows"] if r["id"] == self.trip.id)
        self.assertGreater(Decimal(str(row["correction"]["refund"])), 0)
        self.assertGreater(Decimal(str(data["customer"]["totals"]["correction_refund"])), 0)
        r = self.client.get(reverse("api:report", args=["corrections"]), {"format": "csv"})
        self.assertEqual(r.status_code, 200)
        body = b"".join(r.streaming_content).decode("utf-8-sig")
        self.assertIn("К-1/", body)
        self.login(PT)
        r = self.client.get(reverse("api:report", args=["corrections"]), {"format": "csv"})
        body = b"".join(r.streaming_content).decode("utf-8-sig")
        self.assertEqual(body.count("К-"), 1)  # лише своє коригування до рахунку на фрахт


@override_settings(PLATFORM_FEE_PER_T="10")
class OwnFleetCorrectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        quiet("load_demo_fleet")
        quiet("load_demo_own_fleet")
        cls.operator = User.objects.create_superuser(email="op2@shliakh.example", password="x")

    def test_no_corrections_for_own_fleet(self):
        trip = Trip.objects.filter(allocation__own_fleet=True, status=Trip.Status.DELIVERED).first()
        self.assertIsNotNone(trip)
        self.assertFalse(Invoice.objects.filter(trip=trip).exists())
        corrections.correct_weight(trip, unloaded_t=(trip.unloaded_t or Decimal("20")) - Decimal("1"), ticket="Т-1",
                                   reason="Повторне зважування", user=self.operator)
        self.assertFalse(InvoiceCorrection.objects.filter(trip=trip).exists())
        self.assertEqual(corrections.sync(trip, InvoiceCorrection.Reason.OTHER, "перевірка"), [])
