"""Рахунок і акт на фрахт з вибраних ТТН (billing/freight_bills.py): формування (одна ТТН — один рядок, ТТН не
потрапляє двічі, лише один замовник, свій транспорт і спір — ні), суми й ПДВ як у billing.amounts, нумерація без
гонок, права (диспетчер, чужа компанія, замовник не формує), підпис / зауваження / анулювання, коригування до
документа, звірка, «Фінанси», реєстр ТТН, Excel."""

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
from orders.models import Allocation, Order
from trips import compensation as comp
from trips import services as trip_services
from trips.models import Compensation, Dispute, Trip

from . import corrections, freight_bills, invoices, reconciliation, services
from .legacy_testing import issue_legacy_freight_invoice
from .models import FreightBill, FreightBillCounter, FreightBillLine, InvoiceCorrection

AGRO = "logist@agro-shid.example"        # замовник (логіст: бачить суми, не підписує фінансові документи)
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042 (компанія з однієї людини — може все)
DK = "dispatch@dnipro-cargo.example"     # перевізник рейсів 1036 — чужий для 1042
TERMINAL = "terminal@chzt.example"       # одержувач
P = Membership.Position
S = FreightBill.State
User = get_user_model()


def quiet(name):
    call_command(name, stdout=io.StringIO())


@override_settings(PLATFORM_FEE_PER_T="10", DISPUTE_ACCEPTANCE_DAYS=5, SHORTAGE_DISPUTE_HOURS=24 * 3650)
class FreightBillTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        quiet("load_demo_trips")
        cls.operator = User.objects.create_superuser(email="op@shliakh.example", password="x")
        now = timezone.now()
        # доставлені рейси 1042 і 1036 — приймання підписано одержувачем
        Trip.objects.filter(status=Trip.Status.DELIVERED).update(signed_consignee_at=now)

    def setUp(self):
        self.t1, self.t2, self.t3 = (self.trip(1042, n) for n in (1, 2, 3))
        self.carrier, self.customer = self.t1.carrier, self.t1.order.customer

    def trip(self, order, seq):
        return Trip.objects.select_related("allocation__order", "allocation__carrier").get(
            allocation__order__number=order, seq=seq)

    def login(self, who):
        self.client.force_login(who if isinstance(who, User) else User.objects.get(email=who))

    def colleague(self, email, company, position):
        user = User.objects.create_user(email=email, password="x", first_name="Колега", last_name=position)
        Membership.objects.create(user=user, company=company, position=position)
        return user

    def make(self, *trips, user=None):
        return freight_bills.create(self.carrier, [t.pk for t in trips], user)

    def post(self, name, *args, data=None):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    # --- формування, суми, ПДВ -----------------------------------------------------------------

    def test_one_ttn_one_line_and_sums_match_amounts(self):
        bill = self.make(self.t1, self.t2)
        lines = list(bill.lines.order_by("position"))
        self.assertEqual([ln.trip_id for ln in lines], [self.t1.pk, self.t2.pk])
        for ln, t in zip(lines, (self.t1, self.t2)):
            a = services.amounts(t)
            self.assertEqual(ln.freight, a["freight"])
            self.assertEqual(ln.idle_sum, a["idle"])
            self.assertEqual(ln.redirect_total, a["redirect"])
            self.assertEqual(ln.total, a["freight"] + a["idle"] + a["redirect"])
            self.assertEqual(ln.weight_t, a["freight_weight_t"])
            self.assertEqual(ln.ttn_number, t.ttn_number)
            self.assertIn(t.ttn_number, ln.description)
        self.assertEqual(bill.total, sum(ln.total for ln in lines))
        self.assertEqual(bill.freight_total, sum(ln.freight for ln in lines))
        self.assertEqual((bill.carrier, bill.customer, bill.state), (self.carrier, self.customer, S.ISSUED))
        self.assertEqual(bill.vat, Decimal("0.00"))  # перевізник не платник ПДВ
        self.assertEqual(bill.issuer_details["code"], self.carrier.code)
        self.assertEqual(bill.payer_details["code"], self.customer.code)
        yy = f"{bill.date:%y}"
        self.assertEqual((bill.invoice_number, bill.act_number), (f"1/{yy}", f"А-1/{yy}"))
        # у журналі рейсу — запис, у журналі дій — подія, замовнику — сповіщення
        self.assertTrue(self.t1.events.filter(note__contains=bill.invoice_number).exists())
        from audit.models import AuditEntry
        self.assertTrue(AuditEntry.objects.filter(action="freight_bill_created").exists())
        self.assertTrue(Notification.objects.filter(company=self.customer, kind=Notification.Kind.FREIGHT_BILL).exists())

    def test_vat_extracted_for_vat_payer(self):
        Company.objects.filter(pk=self.carrier.pk).update(is_vat_payer=True, vat_number="123456789012")
        self.carrier.refresh_from_db()
        bill = self.make(self.t1, self.t2)
        self.assertTrue(bill.vat_payer)
        self.assertEqual(bill.vat, invoices.vat_of(bill.total, True))
        self.assertEqual(bill.vat, services.money(bill.total / 6))

    def test_ttn_only_once(self):
        self.make(self.t1)
        with self.assertRaisesMessage(ValidationError, "уже в іншому"):
            self.make(self.t1, self.t2)
        self.assertEqual(FreightBillLine.objects.filter(trip=self.t1, active=True).count(), 1)
        ids = {t.pk for t in freight_bills.candidates({self.carrier.pk})}
        self.assertNotIn(self.t1.pk, ids)
        self.assertIn(self.t2.pk, ids)

    def test_one_customer_only_and_own_ttn_only(self):
        other = self.trip(1036, 1)
        with self.assertRaisesMessage(ValidationError, "своїми ТТН"):
            self.make(self.t1, other)  # ТТН чужого перевізника
        stranger = Company.objects.create(legal_form="ТОВ", name="Інший замовник", code="99999991",
                                          legal_address="м. Київ", is_customer=True)
        Allocation.objects.filter(pk=other.allocation_id).update(carrier=self.carrier)
        Order.objects.filter(pk=other.order.pk).update(customer=stranger)
        with self.assertRaisesMessage(ValidationError, "одного замовника"):
            self.make(self.t1, self.trip(1036, 1))
        with self.assertRaises(ValidationError):
            freight_bills.create(self.carrier, [])

    def test_open_dispute_and_unsigned_acceptance_forbidden(self):
        trip_services.open_dispute(self.t1, self.customer, Dispute.Role.CUSTOMER, Dispute.Reason.OTHER,
                                   "Опис вимоги за рейсом")
        t1 = self.trip(1042, 1)
        self.assertIn("спір", freight_bills.blocked_reason(t1))
        with self.assertRaisesMessage(ValidationError, "спір"):
            self.make(t1)
        Trip.objects.filter(pk=self.t2.pk).update(signed_consignee_at=None)
        self.assertIn("Одержувач", freight_bills.blocked_reason(self.trip(1042, 2)))
        with self.assertRaises(ValidationError):
            self.make(self.trip(1042, 2))
        moving = self.trip(1042, 9)
        self.assertIn("не доставлено", freight_bills.blocked_reason(moving))

    def test_pending_idle_act_is_warning_and_signed_act_goes_into_line(self):
        d = trip_services.open_dispute(self.t1, self.carrier, Dispute.Role.CARRIER, Dispute.Reason.IDLE,
                                       "Простій на вивантаженні", claim_amount=Decimal("700"))
        trip_services.respond_dispute(d, self.customer, agree=True)
        c = Compensation.objects.get(dispute=d)
        t1 = self.trip(1042, 1)
        self.assertEqual(freight_bills.blocked_reason(t1), "")
        self.assertTrue(freight_bills.warnings(t1))  # акт ще не підписано — попередження
        comp.sign_settlement(c, "customer")
        comp.sign_settlement(Compensation.objects.get(pk=c.pk), "carrier")
        t1 = self.trip(1042, 1)
        bill = self.make(t1)
        line = bill.lines.get()
        self.assertEqual(line.adjust_total, Decimal("700.00"))
        self.assertEqual(line.adjust_lines[0]["key"], f"idle_act:{c.pk}")
        self.assertEqual(line.total, services.amounts(t1)["freight"] + line.idle_sum + Decimal("700.00"))
        # коригування не потрібне: акт уже в документі (повторна звірка нічого не створює)
        self.assertEqual(corrections.sync(t1, InvoiceCorrection.Reason.OTHER, "перевірка"), [])

    # --- нумерація ------------------------------------------------------------------------------

    def test_numbering_with_lock_and_after_legacy_invoices(self):
        issue_legacy_freight_invoice(self.t3)  # старий рахунок на фрахт перевізника цього року
        legacy_seq = self.t3.invoices.get(kind="freight").seq
        year = timezone.localdate().year
        with CaptureQueriesContext(connection) as ctx:
            bill = self.make(self.t1)
        self.assertTrue(any("FOR UPDATE" in q["sql"] for q in ctx.captured_queries))
        self.assertEqual(bill.invoice_seq, legacy_seq + 1)  # номери рахунків перевізника не повторюються
        self.assertEqual(bill.act_seq, 1)
        second = self.make(self.t2)
        self.assertEqual((second.invoice_seq, second.act_seq), (legacy_seq + 2, 2))
        self.assertEqual(FreightBillCounter.objects.get(company=self.carrier, kind="act", year=year).last, 2)
        self.assertEqual(freight_bills.next_number(self.carrier.pk, "act", year + 1), 1)  # новий рік — з 1

    # --- підпис, зауваження, анулювання ---------------------------------------------------------

    def test_sign_object_cancel_flow(self):
        bill = self.make(self.t1, self.t2)
        accountant = self.colleague("buh@agro-shid.example", self.customer, P.ACCOUNTANT)
        self.login(AGRO)  # логіст замовника бачить, але не підписує
        r = self.client.get(reverse("api:freight-bill", args=[bill.id])).json()
        self.assertEqual((r["side"], r["can_sign"], r["can_cancel"]), ("customer", False, False))
        self.assertEqual(len(r["lines"]), 2)
        self.assertEqual(self.post("freight-bill-sign", bill.id).status_code, 403)
        self.login(accountant)
        r = self.post("freight-bill-object", bill.id, data={"text": "Вага в ТТН 1 не та"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["state"], S.OBJECTED)
        self.assertTrue(Notification.objects.filter(company=self.carrier, kind=Notification.Kind.FREIGHT_BILL,
                                                    text__contains="Вага в ТТН 1").exists())
        self.assertEqual(self.post("freight-bill-cancel", bill.id).status_code, 403)  # замовник не анулює
        # перевізник анулює — ТТН повертаються до вибору
        self.login(PT)
        self.assertEqual(self.post("freight-bill-sign", bill.id).status_code, 403)  # перевізник не підписує
        r = self.post("freight-bill-cancel", bill.id, data={"reason": "Виправлю вагу"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["state"], S.CANCELLED)
        self.assertFalse(FreightBillLine.objects.filter(bill=bill, active=True).exists())
        self.assertIn(self.t1.pk, {t.pk for t in freight_bills.candidates({self.carrier.pk})})
        again = self.make(self.trip(1042, 1), self.trip(1042, 2))
        self.assertNotEqual(again.invoice_number, bill.invoice_number)  # номер анульованого не повторюється
        # підписаний акт анулювати не можна
        self.login(accountant)
        r = self.post("freight-bill-sign", again.id)
        self.assertEqual(r.json()["state"], S.SIGNED)
        self.assertEqual(self.post("freight-bill-sign", again.id).status_code, 400)
        self.login(PT)
        self.assertEqual(self.post("freight-bill-cancel", again.id).status_code, 400)
        self.assertTrue(Notification.objects.filter(company=self.carrier, text__contains="підписав акт").exists())

    # --- права ----------------------------------------------------------------------------------

    def test_rights(self):
        url_new = reverse("api:freight-bill-create")
        self.login(PT)  # компанія з однієї людини — може все
        r = self.client.get(url_new).json()
        ids = {row["id"] for row in r["results"]}
        self.assertTrue({self.t1.pk, self.t2.pk} <= ids)
        self.assertNotIn(self.trip(1036, 1).pk, ids)  # чужі ТТН не пропонуються
        r = self.post("freight-bill-create", data={"trip_ids": [self.t1.pk]})
        self.assertEqual(r.status_code, 201, r.content)
        bill_id = r.json()["id"]
        # диспетчер перевізника (у компанії вже не одна людина) — без сум: ні списку, ні формування
        self.colleague("buh@pivdentrans.example", self.carrier, P.ACCOUNTANT)
        self.login(PT)
        self.assertEqual(self.client.get(url_new).status_code, 403)
        self.assertEqual(self.post("freight-bill-create", data={"trip_ids": [self.t2.pk]}).status_code, 403)
        self.assertEqual(self.client.get(reverse("api:freight-bill", args=[bill_id])).status_code, 403)
        self.login("buh@pivdentrans.example")  # бухгалтер перевізника — може
        self.assertEqual(self.post("freight-bill-create", data={"trip_ids": [self.t2.pk]}).status_code, 201)
        # замовник формувати не може (не перевізник)
        self.login(AGRO)
        r = self.post("freight-bill-create", data={"trip_ids": [self.t3.pk]})
        self.assertEqual(r.status_code, 403)
        # чужі компанії документа не бачать
        for email in (DK, TERMINAL):
            self.login(email)
            self.assertIn(self.client.get(reverse("api:freight-bill", args=[bill_id])).status_code, (403, 404), email)
            listed = self.client.get(reverse("api:freight-bills"))
            self.assertTrue(listed.status_code == 403 or bill_id not in {b["id"] for b in listed.json()["results"]})
        self.login(DK)
        r = self.post("freight-bill-create", data={"trip_ids": [self.t3.pk]})
        self.assertEqual(r.status_code, 400)  # не свої ТТН
        self.assertIn("своїми ТТН", r.json()["detail"])

    # --- коригування, звірка, «Фінанси», реєстр ТТН, Excel ---------------------------------------

    def test_weight_fix_corrects_bill_line(self):
        bill = self.make(self.t1, self.t2)
        line = bill.lines.get(trip=self.t1)
        new_weight = self.t1.unloaded_t - Decimal("0.5")
        corrections.correct_weight(self.t1, unloaded_t=new_weight, ticket="Т-77", reason="Помилка в талоні",
                                   user=self.operator)
        corr = InvoiceCorrection.objects.get(freight_bill=bill)
        trip = self.trip(1042, 1)
        self.assertIsNone(corr.invoice_id)
        self.assertEqual((corr.trip_id, corr.issuer, corr.payer), (self.t1.pk, self.carrier, self.customer))
        self.assertEqual(corr.before_total, line.total)
        weight = comp.freight_weight(trip)
        self.assertEqual(corr.after_total, line.total - line.freight + services.money(line.price * weight))
        self.assertLess(corr.difference, 0)
        self.assertEqual((corr.doc_kind, corr.doc_number), ("freight", bill.invoice_number))
        # документ не переписано; друга ТТН не коригується
        bill.refresh_from_db()
        self.assertEqual(bill.lines.get(trip=self.t1).total, line.total)
        self.assertFalse(InvoiceCorrection.objects.filter(freight_bill=bill, trip=self.t2).exists())
        # ланцюжок: «було» наступного — «стало» попереднього
        corrections.correct_weight(trip, unloaded_t=new_weight + Decimal("0.2"), ticket="Т-78", reason="Повторне",
                                   user=self.operator)
        second = InvoiceCorrection.objects.filter(freight_bill=bill).latest("id")
        self.assertEqual(second.before_total, corr.after_total)
        # бачать перевізник і замовник; у документі — коригування
        self.login(PT)
        r = self.client.get(reverse("api:trip-corrections", args=[self.t1.id])).json()
        self.assertEqual({i["freight_bill_id"] for i in r["items"] if i["kind"] == "freight"}, {bill.id})
        d = self.client.get(reverse("api:trip-correction", args=[self.t1.id, corr.id])).json()
        self.assertEqual((d["invoice_number"], d["act_number"]), (bill.invoice_number, bill.act_number))
        self.assertEqual(Decimal(str(d["invoice_total"])), line.total)
        doc = self.client.get(reverse("api:freight-bill", args=[bill.id])).json()
        self.assertEqual([c["number"] for c in doc["corrections"]], [corr.number, second.number])
        fin = corrections.finance_info(self.trip(1042, 1), as_customer=False)
        self.assertEqual(fin["freight"], corr.difference + second.difference)

    def test_reconciliation_counts_bill_and_corrections(self):
        bill = self.make(self.t1, self.t2)
        entries = [e for e in reconciliation.counterparty_entries(self.carrier, self.customer)[0] if e.kind == "invoice"]
        self.assertEqual([(e.debit, e.credit) for e in entries], [(bill.total, 0)])
        self.assertIn(bill.act_number, entries[0].document)
        theirs = [e for e in reconciliation.counterparty_entries(self.customer, self.carrier)[0] if e.kind == "invoice"]
        self.assertEqual([(e.debit, e.credit) for e in theirs], [(0, bill.total)])
        corrections.correct_weight(self.t1, unloaded_t=self.t1.unloaded_t - Decimal("1"), ticket="Т-1", reason="x",
                                   user=self.operator)
        corr = InvoiceCorrection.objects.get(freight_bill=bill)
        mine = [e for e in reconciliation.counterparty_entries(self.carrier, self.customer)[0] if e.kind == "correction"]
        self.assertEqual([(e.debit, e.credit) for e in mine], [(0, -corr.difference)])
        # анульований документ (разом із коригуваннями) у звірку не йде
        freight_bills.cancel(bill, None)
        kinds = {e.kind for e in reconciliation.counterparty_entries(self.carrier, self.customer)[0]}
        self.assertFalse(kinds & {"invoice", "correction"})

    def test_finance_trip_card_registry_and_excel(self):
        bill = self.make(self.t1)
        self.login(PT)
        rows = self.client.get(reverse("api:finance"), {"side": "carrier"}).json()["carrier"]["rows"]
        r1 = next(r for r in rows if r["id"] == self.t1.id)
        r2 = next(r for r in rows if r["id"] == self.t2.id)
        self.assertEqual(r1["freight_bill"]["invoice_number"], bill.invoice_number)
        self.assertIsNone(r2["freight_bill"])
        self.assertEqual(r2["bill_blocked"], "")  # можна включити
        card = self.client.get(reverse("api:trip-invoices", args=[self.t1.id])).json()
        self.assertEqual(card["freight_bill"]["act_number"], bill.act_number)
        card2 = self.client.get(reverse("api:trip-invoices", args=[self.t2.id])).json()
        self.assertEqual((card2["freight_bill"], card2["freight_blocked"]), (None, ""))
        # реєстр ТТН: колонка й фільтр «у рахунку»
        reg = self.client.get(reverse("api:ttn-registry"), {"billed": "yes"}).json()
        self.assertEqual([r["id"] for r in reg], [self.t1.id])
        self.assertEqual(reg[0]["freight_bill"]["invoice_number"], bill.invoice_number)
        reg = self.client.get(reverse("api:ttn-registry"), {"billed": "no"}).json()
        self.assertIn(self.t2.id, {r["id"] for r in reg})
        self.assertNotIn(self.t1.id, {r["id"] for r in reg})
        self.assertTrue(all(r["billable"] for r in reg))
        # Excel: реєстр рахунків і актів — обидва аркуші
        r = self.client.get(reverse("api:report", args=["freight_bills"]))
        self.assertEqual(r.status_code, 200)
        csv = b"".join(self.client.get(reverse("api:report", args=["freight_bills"]),
                                       {"format": "csv", "sheet": "lines"}).streaming_content).decode("utf-8-sig")
        self.assertIn(self.t1.ttn_number, csv)
        # одержувач у реєстрі ТТН бачить рейс, але не рахунок
        self.login(TERMINAL)
        reg = self.client.get(reverse("api:ttn-registry")).json()
        self.assertTrue(all("freight_bill" not in r for r in reg))


@override_settings(PLATFORM_FEE_PER_T="10")
class OwnFleetFreightBillTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        quiet("load_demo_fleet")
        quiet("load_demo_own_fleet")

    def test_own_fleet_not_billable(self):
        trip = Trip.objects.filter(allocation__own_fleet=True, status=Trip.Status.DELIVERED).first()
        self.assertIsNotNone(trip)
        Trip.objects.filter(pk=trip.pk).update(signed_consignee_at=timezone.now())
        trip.refresh_from_db()
        self.assertIn("Свій транспорт", freight_bills.blocked_reason(trip))
        self.assertNotIn(trip.pk, {t.pk for t in freight_bills.candidates({trip.allocation.carrier_id})})
        with self.assertRaisesMessage(ValidationError, "Свій транспорт"):
            freight_bills.create(trip.allocation.carrier, [trip.pk])
