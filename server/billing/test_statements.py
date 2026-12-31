"""Місячний акт послуг платформи (billing/statements.py) і акт звірки (billing/reconciliation.py)."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from companies.models import Company, Membership
from orders.models import Allocation
from notifications.models import Notification
from trips.models import Trip

from . import freight_bills, invoices, reconciliation, services, statements
from .models import CompanyTariff, Invoice, PlatformAct, PlatformActLine, TripPayment

AGRO = "logist@agro-shid.example"        # замовник (логіст: суми бачить, акт не підписує)
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний
MARCH = datetime.date(2026, 3, 1)
APRIL = datetime.date(2026, 4, 1)
TODAY = datetime.date(2026, 12, 31)


def at(day: datetime.date, hour=12) -> datetime.datetime:
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour)))


@override_settings(PLATFORM_FEE_PER_T="10", PLATFORM_ACT_ACCEPT_DAYS=5, PLATFORM_VAT_PAYER="")
class StatementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        first = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=1)
        same = list(Trip.objects.filter(allocation=first.allocation).order_by("seq"))  # один перевізник
        cls.a, cls.b, cls.c = same[:3]
        cls.d = Trip.objects.filter(allocation__order__number=1042).exclude(allocation=first.allocation).first()
        cls.customer = cls.a.allocation.order.customer
        cls.carrier = cls.a.allocation.carrier
        User = get_user_model()
        cls.accountant = User.objects.create_user(email="buh@agro-shid.example", password="x")
        Membership.objects.create(user=cls.accountant, company=cls.customer, position=Membership.Position.ACCOUNTANT)
        cls.dispatcher = User.objects.create_user(email="disp@agro-shid.example", password="x")
        Membership.objects.create(user=cls.dispatcher, company=cls.customer, position=Membership.Position.DISPATCHER)
        # рахунки демо-рейсів не мають потрапляти в березень 2026: їхні дати — не раніше демо-рейсів
        for t in (cls.a, cls.b, cls.c, cls.d):
            Invoice.objects.filter(trip=t).delete()
            TripPayment.objects.filter(trip=t).delete()
            Trip.objects.filter(pk=t.pk).update(status=Trip.Status.IN_TRANSIT, delivered_at=None)

    def deliver(self, trip, day, tonnes, fee=None, reserved_on=None):
        """Рейс доставлено day з вагою tonnes; fee — резерв з цією ставкою (reserved_on — дата резерву)."""
        if fee is not None:
            p = TripPayment.objects.create(trip=trip, fee_per_t=Decimal(fee), reserved_amount=Decimal("1000"))
            TripPayment.objects.filter(pk=p.pk).update(reserved_at=at(reserved_on or day, 9))
        Trip.objects.filter(pk=trip.pk).update(status=Trip.Status.DELIVERED, delivered_at=at(day),
                                               unloaded_t=Decimal(tonnes))
        trip = Trip.objects.get(pk=trip.pk)
        invoices.issue_invoices(trip)
        return trip

    def close(self, period=MARCH, **kw):
        return statements.close_month(period, today=TODAY, **kw)

    def login(self, user):
        self.client.force_login(user if not isinstance(user, str) else get_user_model().objects.get(email=user))

    # --- суми -----------------------------------------------------------------------------------------

    def test_month_sums_with_welcome_and_mid_month_tariff_change(self):
        """Пільговий тариф 0 грн/т до 10.03, з 11.03 — індивідуальний 7 грн/т; один рейс без резерву."""
        CompanyTariff.objects.create(company=self.customer, fee_per_t=0, valid_from=MARCH,
                                     valid_to=datetime.date(2026, 3, 10), welcome=True, note="Пільговий місяць")
        CompanyTariff.objects.create(company=self.customer, fee_per_t=7, valid_from=datetime.date(2026, 3, 11),
                                     note="Домовленість 2026")
        self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=0, reserved_on=datetime.date(2026, 3, 5))
        self.deliver(self.b, datetime.date(2026, 3, 16), "24.5", fee=7, reserved_on=datetime.date(2026, 3, 15))
        c = self.deliver(self.c, datetime.date(2026, 3, 20), "20")  # без резерву: ставка на сьогодні — 10
        no_reserve_fee = Invoice.objects.get(trip=c, kind=Invoice.Kind.COMMISSION).total

        [act] = self.close()
        self.assertEqual(act.customer, self.customer)
        self.assertEqual((act.date, act.year, act.number), (datetime.date(2026, 3, 31), 2026, f"А-{act.seq}/26"))
        lines = {ln.trip_id: ln for ln in act.lines.all()}
        self.assertEqual(set(lines), {self.a.id, self.b.id, self.c.id})
        self.assertEqual((lines[self.a.id].fee_per_t, lines[self.a.id].total), (Decimal("0.00"), Decimal("0.00")))
        self.assertEqual(lines[self.a.id].tariff, "пільговий, 0 грн/т")
        self.assertEqual((lines[self.b.id].fee_per_t, lines[self.b.id].total), (Decimal("7.00"), Decimal("171.50")))
        self.assertEqual(lines[self.b.id].tariff, "Домовленість 2026")
        self.assertTrue(lines[self.b.id].paid_by_reserve)
        self.assertFalse(lines[self.c.id].paid_by_reserve)
        self.assertEqual(act.total, Decimal("171.50") + no_reserve_fee)
        self.assertEqual(act.tonnes, Decimal("69.5"))
        self.assertEqual(act.reserved_total, Decimal("171.50"))
        self.assertEqual(act.due_total, no_reserve_fee)
        self.assertTrue(act.invoice_number.startswith("М-"))
        self.assertEqual(act.vat, Decimal("0.00"))  # платформа не платник ПДВ (налаштування)
        # знімок реквізитів замовника
        self.assertEqual(act.payer_details["code"], self.customer.code)

    def test_act_total_equals_trip_invoices_no_double_charge(self):
        """Акт лише зводить рахунки за рейсами: сума акта = сума рахунків, рахунок — рівно в одному акті."""
        self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        self.deliver(self.b, datetime.date(2026, 3, 16), "24")
        [act] = self.close()
        trip_invoices = Invoice.objects.filter(trip__in=[self.a, self.b], kind=Invoice.Kind.COMMISSION)
        self.assertEqual(act.total, sum(i.total for i in trip_invoices))
        self.assertEqual(PlatformActLine.objects.filter(invoice__in=trip_invoices).count(), 2)
        # плату рейсу без резерву вже виставлено в рахунку за місяць — резерв її вдруге не візьме
        b = Trip.objects.get(pk=self.b.pk)
        self.assertTrue(statements.in_month_invoice(b))
        self.assertFalse(services.can_reserve(b))

    @override_settings(PLATFORM_VAT_PAYER="1")
    def test_vat_when_platform_is_vat_payer(self):
        self.deliver(self.a, datetime.date(2026, 3, 6), "30", fee=10)
        [act] = self.close()
        self.assertEqual((act.total, act.vat, act.vat_payer), (Decimal("300.00"), Decimal("50.00"), True))
        self.assertEqual(act.due_total, Decimal("0.00"))
        self.assertEqual(act.invoice_number, "")  # усе сплачено резервом — рахунку за місяць немає

    # --- ідемпотентність, свій транспорт, пізні рахунки -----------------------------------------------

    def test_closing_is_idempotent_and_numbers_sequential(self):
        self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        first = self.close()
        self.assertEqual(len(first), 1)
        self.assertEqual(self.close(), [])
        out = io.StringIO()
        with self.settings():
            call_command("close_platform_month", "--month", "2026-03", stdout=out)
        self.assertIn("нових актів немає", out.getvalue())
        self.assertEqual(PlatformAct.objects.filter(customer=self.customer, period=MARCH).count(), 1)
        self.assertEqual(PlatformActLine.objects.filter(trip=self.a).count(), 1)
        # наступний місяць — наступний номер
        self.deliver(self.b, datetime.date(2026, 4, 2), "20", fee=10)
        [april] = self.close(APRIL)
        self.assertEqual(april.seq, first[0].seq + 1)

    def test_current_month_cannot_be_closed(self):
        with self.assertRaises(ValidationError):
            statements.close_month(datetime.date(2026, 12, 1), today=TODAY)

    def test_own_fleet_not_included(self):
        own = self.d
        Allocation.objects.filter(pk=own.allocation_id).update(own_fleet=True, offer=None)
        self.deliver(own, datetime.date(2026, 3, 8), "25")
        self.assertFalse(Invoice.objects.filter(trip=own).exists())
        self.assertEqual(self.close(), [])
        self.assertFalse(PlatformActLine.objects.filter(trip=own).exists())

    def test_late_invoice_goes_to_next_closing(self):
        self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        [march] = self.close()
        self.deliver(self.b, datetime.date(2026, 3, 28), "20", fee=10)  # рахунок з'явився після закриття
        self.assertEqual(self.close(), [])  # березень уже закрито
        [april] = self.close(APRIL)
        line = april.lines.get()
        self.assertEqual(line.trip_id, self.b.id)
        self.assertTrue(statements.document(april)["lines"][0]["earlier_period"])
        self.assertEqual(march.lines.count(), 1)

    def test_notification_to_director_and_accountant_only(self):
        self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        [act] = self.close()
        users = set(Notification.objects.filter(kind=Notification.Kind.PLATFORM_ACT).values_list("user", flat=True))
        self.assertIn(self.accountant.pk, users)
        self.assertNotIn(self.dispatcher.pk, users)
        logist = get_user_model().objects.get(email=AGRO)
        self.assertNotIn(logist.pk, users)

    # --- кабінет: права, підпис, мовчання ------------------------------------------------------------

    def test_api_rights_sign_and_silent_acceptance(self):
        self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        [act] = self.close()
        url = reverse("api:platform-act", args=[act.id])
        self.login(self.dispatcher)
        self.assertEqual(self.client.get(reverse("api:platform-acts")).status_code, 403)
        self.login(AGRO)
        data = self.client.get(reverse("api:platform-acts")).json()
        self.assertEqual([a["id"] for a in data["results"]], [act.id])
        self.assertFalse(data["can_sign"])
        self.assertEqual(self.client.post(reverse("api:platform-act-sign", args=[act.id])).status_code, 403)
        self.login(MLYN)
        self.assertIn(self.client.get(url).status_code, (403, 404))
        # мовчання: строк минув — акт прийнято
        PlatformAct.objects.filter(pk=act.pk).update(created_at=timezone.now() - datetime.timedelta(days=6))
        self.login(self.accountant)
        doc = self.client.get(url).json()
        self.assertEqual(doc["state"], PlatformAct.State.ACCEPTED)
        self.assertEqual(self.client.post(reverse("api:platform-act-sign", args=[act.id])).status_code, 400)

    def test_sign_and_object(self):
        self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        self.deliver(self.b, datetime.date(2026, 4, 3), "25", fee=10)
        [march] = self.close()
        [april] = self.close(APRIL)
        self.login(self.accountant)
        r = self.client.post(reverse("api:platform-act-sign", args=[march.id]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["state"], PlatformAct.State.SIGNED)
        r = self.client.post(reverse("api:platform-act-object", args=[april.id]), {"text": "Не наш рейс"},
                             content_type="application/json")
        self.assertEqual(r.json()["state"], PlatformAct.State.OBJECTED)
        # заперечений акт мовчанням не приймається
        PlatformAct.objects.filter(pk=april.pk).update(created_at=timezone.now() - datetime.timedelta(days=30))
        self.assertEqual(statements.accept_overdue(), 0)
        self.assertEqual(self.client.get(reverse("api:report", args=["platform_acts"])).status_code, 200)

    # --- акт звірки ----------------------------------------------------------------------------------

    def test_reconciliation_saldo(self):
        """Рахунок на фрахт — кредит замовника; виплата з резерву — дебет; сальдо на початок і кінець.
        Рахунок на фрахт — рахунок і акт перевізника з вибраних ТТН (billing/freight_bills.py)."""
        a = self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        Trip.objects.filter(pk=a.pk).update(signed_consignee_at=at(datetime.date(2026, 4, 2)))
        b = self.deliver(self.b, datetime.date(2026, 3, 20), "20")  # без резерву: не сплачено
        Trip.objects.filter(pk=b.pk).update(signed_consignee_at=at(datetime.date(2026, 3, 20), 15))
        bill = freight_bills.create(self.carrier, [a.pk, b.pk], on=datetime.date(2026, 3, 21))
        fa = bill.lines.get(trip=a).total
        fb = bill.lines.get(trip=b).total
        paid = reconciliation._paid_freight(Trip.objects.get(pk=a.pk))
        self.assertEqual(paid, fa)  # простою й компенсацій немає — виплачено повністю

        s = reconciliation.statement(self.customer, self.carrier, datetime.date(2026, 4, 1),
                                     datetime.date(2026, 4, 30))
        self.assertEqual(s["opening"], -(fa + fb))  # ми (замовник) винні перевізнику за березень
        self.assertEqual((s["debit"], s["credit"]), (paid, Decimal("0.00")))
        self.assertEqual(s["closing"], -fb)
        self.assertEqual(s["mirror"]["closing"], fb)  # з боку перевізника — йому винні
        # з боку перевізника — дзеркально
        c = reconciliation.statement(self.carrier, self.customer, datetime.date(2026, 3, 1), datetime.date(2026, 4, 30))
        self.assertEqual((c["opening"], c["debit"], c["credit"], c["closing"]),
                         (Decimal("0.00"), fa + fb, paid, fb))

        # платформа: рахунки на послуги — кредит, плата з резерву після виплати — дебет
        p = reconciliation.statement(self.customer, None, datetime.date(2026, 3, 1), datetime.date(2026, 4, 30))
        fee_b = Invoice.objects.get(trip=b, kind=Invoice.Kind.COMMISSION).total
        self.assertEqual(p["closing"], -fee_b)
        [act] = self.close()
        statements.mark_invoice_paid(act, at(datetime.date(2026, 4, 10)))
        p = reconciliation.statement(self.customer, None, datetime.date(2026, 3, 1), datetime.date(2026, 4, 30))
        self.assertEqual(p["closing"], Decimal("0.00"))  # рахунок за місяць оплачено — без подвійного

    def test_reconciliation_api_rights(self):
        a = self.deliver(self.a, datetime.date(2026, 3, 6), "25", fee=10)
        Trip.objects.filter(pk=a.pk).update(signed_consignee_at=at(datetime.date(2026, 4, 2)))
        freight_bills.create(self.carrier, [a.pk], on=datetime.date(2026, 3, 7))  # один рядок звірки в березні
        url = reverse("api:reconciliation")
        params = {"counterparty": self.carrier.id, "date_from": "2026-03-01", "date_to": "2026-03-31"}
        self.login(AGRO)
        r = self.client.get(url, params)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(r.json()["rows"]), 1)
        self.assertEqual(self.client.get(url, {**params, "counterparty": "platform"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("api:report", args=["reconciliation"]), params).status_code, 200)
        self.login(self.dispatcher)
        self.assertEqual(self.client.get(url, params).status_code, 403)
        stranger = Company.objects.create(legal_form="ТОВ", name="Без спільних угод", code="99999990",
                                          legal_address="м. Київ", is_carrier=True)
        self.login(AGRO)
        self.assertEqual(self.client.get(url, {**params, "counterparty": stranger.id}).status_code, 404)
