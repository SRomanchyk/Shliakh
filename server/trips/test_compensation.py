"""Компенсації (задача 2.7): формула недостачі 4.2, ліміти 4.3, вага для фрахту (ПС-14), стани
претензії й акта врегулювання, коригування простою, прийняття мовчанням."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from billing import services as billing
from orders.models import Order
from orders.services import publish
from trips import compensation as comp
from trips import services
from trips.models import Compensation, Dispute, Trip

C = Compensation


def set_weights(trip, loaded, unloaded):
    Trip.objects.filter(pk=trip.pk).update(loaded_t=Decimal(loaded), unloaded_t=Decimal(unloaded))
    return Trip.objects.select_related("allocation__order").get(pk=trip.pk)


@override_settings(PLATFORM_FEE_PER_T="10")
class FormulaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.get(allocation__order__number=1042, seq=1)
        cls.order = cls.trip.order

    def setUp(self):
        Order.objects.filter(pk=self.order.pk).update(cargo_price_per_t=Decimal("8000"), natural_loss_percent=None,
                                                      scale_tolerance_percent=Decimal("0"))

    def test_example_from_doc(self):
        """25,40 − 25,08 = 0,32 т; допуск 0,127 т; понад норму 0,193 т × 8 000 = 1 544 грн."""
        t = set_weights(self.trip, "25.40", "25.08")
        calc = comp.shortage_calc(t)
        self.assertEqual(calc["shortage_t"], Decimal("0.32"))
        self.assertEqual(calc["tolerance_t"], Decimal("0.127"))
        self.assertEqual(calc["over_t"], Decimal("0.193"))
        self.assertEqual(calc["amount"], Decimal("1544.00"))
        self.assertEqual(calc["limit"], Decimal("2560.00"))  # уся недостача × ціна
        self.assertEqual(services.computed_claim(t, Dispute.Reason.SHORTAGE), Decimal("1544.00"))

    def test_order_norm_and_scale_tolerance(self):
        Order.objects.filter(pk=self.order.pk).update(natural_loss_percent=Decimal("0.25"),
                                                      scale_tolerance_percent=Decimal("0.1"))
        t = set_weights(self.trip, "25.40", "25.08")
        calc = comp.shortage_calc(t)
        self.assertEqual(calc["norm_percent"], Decimal("0.25"))
        self.assertEqual(calc["tolerance_t"], Decimal("0.089"))  # 25,40 × 0,35 % = 0,0889
        self.assertEqual(calc["amount"], Decimal("1848.00"))  # 0,231 т × 8 000

    def test_within_norm_and_no_price(self):
        t = set_weights(self.trip, "25.40", "25.30")
        self.assertEqual(comp.shortage_calc(t)["amount"], Decimal("0.00"))
        self.assertIsNone(services.computed_claim(t, Dispute.Reason.SHORTAGE))
        Order.objects.filter(pk=self.order.pk).update(cargo_price_per_t=None)
        t = set_weights(self.trip, "25.40", "25.00")
        self.assertIsNone(comp.shortage_calc(t)["amount"])

    def test_freight_weight_basis(self):
        t = set_weights(self.trip, "25.40", "25.08")
        for basis, weight in [("min", "25.08"), ("unloaded", "25.08"), ("loaded", "25.40")]:
            with self.subTest(basis=basis):
                Order.objects.filter(pk=self.order.pk).update(freight_weight=basis)
                t = Trip.objects.select_related("allocation__order").get(pk=t.pk)
                a = billing.amounts(t)
                self.assertEqual(a["freight_weight_t"], Decimal(weight))
                self.assertEqual(a["freight"], billing.money(t.allocation.rate * Decimal(weight)))
                self.assertEqual(a["weight_t"], Decimal("25.08"))  # плата платформи — за вагою вивантаження
        # «менша з двох» при надлишку на вивантаженні — вага завантаження
        Order.objects.filter(pk=self.order.pk).update(freight_weight="min")
        t = set_weights(self.trip, "25.00", "25.10")
        self.assertEqual(billing.amounts(t)["freight_weight_t"], Decimal("25.00"))

    def test_price_required_for_grain_on_publish(self):
        draft = Order.objects.get(pk=self.order.pk)
        draft.pk, draft.number, draft.status, draft.cargo_price_per_t = None, None, Order.Status.DRAFT, None
        draft.save()
        with self.assertRaises(ValidationError) as e:
            publish(draft)
        self.assertIn("cargo_price_per_t", e.exception.message_dict)


# демо-рейси доставлено давно; строк спору про недостачу (24 год) перевіряє api/test_shortage_deadline.py
@override_settings(PLATFORM_FEE_PER_T="10", DISPUTE_ACCEPTANCE_DAYS=5, SHORTAGE_DISPUTE_HOURS=24 * 3650)
class FlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.operator = get_user_model().objects.create_superuser(email="op@shliakh.example", password="x")

    def setUp(self):
        self.trip = set_weights(Trip.objects.get(allocation__order__number=1042, seq=1), "25.40", "25.08")
        Order.objects.filter(pk=self.trip.order.pk).update(cargo_price_per_t=Decimal("8000"))
        self.trip = Trip.objects.select_related("allocation__order").get(pk=self.trip.pk)
        self.customer, self.carrier = self.trip.order.customer, self.trip.carrier

    def open(self, reason=Dispute.Reason.SHORTAGE, role=Dispute.Role.CUSTOMER, company=None, amount=None):
        company = company or {Dispute.Role.CUSTOMER: self.customer, Dispute.Role.CARRIER: self.carrier,
                              Dispute.Role.CONSIGNEE: self.trip.order.consignee}[role]
        return services.open_dispute(self.trip, company, role, reason, "Опис вимоги", claim_amount=amount)

    def test_claim_formed_on_open_by_customer_then_settlement_on_agree(self):
        d = self.open()
        c = d.compensation
        self.assertEqual((c.state, c.kind, c.claimed_amount), (C.State.CLAIM, C.Kind.SHORTAGE, Decimal("1544.00")))
        self.assertEqual(c.calc["over_t"], "0.193")
        services.respond_dispute(d, self.carrier, agree=True)
        c.refresh_from_db()
        self.assertEqual(c.state, C.State.SETTLEMENT)
        self.assertEqual(c.amount, Decimal("1544.00"))
        self.assertEqual(c.withheld_amount, Decimal("1544.00"))
        self.assertEqual(c.freight_amount, billing.amounts(self.trip)["freight"])
        self.assertIsNotNone(c.settlement_due_at)

    def test_consignee_dispute_needs_manual_claim(self):
        d = self.open(role=Dispute.Role.CONSIGNEE)
        self.assertFalse(Compensation.objects.filter(dispute=d).exists())
        self.assertTrue(comp.can_claim(d))
        c = comp.form_claim(d)
        self.assertEqual(c.state, C.State.CLAIM)
        with self.assertRaises(ValidationError):
            comp.form_claim(d)

    def test_rejected_cancels_claim(self):
        d = self.open()
        services.resolve_dispute(d, "Недостача в межах похибки ваг", self.operator, reject=True)
        services.accept_decision(d, self.customer)
        services.accept_decision(d, self.carrier)
        c = Compensation.objects.get(dispute=d)
        self.assertEqual(c.state, C.State.CANCELLED)
        self.assertIsNone(comp.finance_info(Trip.objects.get(pk=self.trip.pk)))

    def test_limit_by_cargo_value_and_freight(self):
        """Сума не більша за вартість недостачі; утримання — не більше фрахту, решта окремо."""
        d = self.open(amount=Decimal("9000"))
        services.resolve_dispute(d, "Задовольнити", self.operator, amount=Decimal("9000"))
        services.accept_decision(d, self.customer)
        services.accept_decision(d, self.carrier)
        c = Compensation.objects.get(dispute=d)
        self.assertEqual(c.amount, Decimal("2560.00"))  # 0,32 т × 8 000
        self.assertEqual(c.calc["limited_from"], "9000.00")
        # фрахт штучно менший за компенсацію — решта окремою вимогою
        c.freight_amount = Decimal("1000.00")
        comp.split(c)
        self.assertEqual((c.withheld_amount, c.separate_amount), (Decimal("1000.00"), Decimal("1560.00")))

    def test_sign_both_sides_and_finance(self):
        d = self.open()
        services.respond_dispute(d, self.carrier, agree=True)
        c = d.compensation
        info = comp.finance_info(Trip.objects.get(pk=self.trip.pk))
        self.assertEqual((info["withheld"], info["pending"], info["final"]), (Decimal("0.00"), Decimal("1544.00"), False))
        comp.sign_settlement(c, "customer")
        with self.assertRaises(ValidationError):
            comp.sign_settlement(c, "customer")
        comp.sign_settlement(c, "carrier")
        c.refresh_from_db()
        self.assertEqual(c.state, C.State.SIGNED)
        info = comp.finance_info(Trip.objects.get(pk=self.trip.pk))
        freight = billing.amounts(self.trip)["freight"]
        self.assertEqual(info["withheld"], Decimal("1544.00"))
        self.assertEqual(info["payout"], freight - Decimal("1544.00"))
        self.assertEqual(info["refund"], Decimal("1544.00"))
        self.assertTrue(info["final"])

    def test_method_insurance_only_if_insured_and_before_signing(self):
        d = self.open()
        services.respond_dispute(d, self.carrier, agree=True)
        c = d.compensation
        with self.assertRaises(ValidationError):
            comp.set_method(c, C.Method.INSURANCE)
        Order.objects.filter(pk=self.trip.order.pk).update(insured=True)
        c = comp.set_method(c, C.Method.INSURANCE)
        self.assertEqual((c.withheld_amount, c.separate_amount), (Decimal("0.00"), Decimal("0.00")))
        c = comp.set_method(c, C.Method.SEPARATE)
        self.assertEqual(c.separate_amount, Decimal("1544.00"))
        comp.sign_settlement(c, "carrier")
        with self.assertRaises(ValidationError):
            comp.set_method(c, C.Method.WITHHOLD)

    def test_carrier_shortage_dispute_gives_no_compensation(self):
        d = self.open(role=Dispute.Role.CARRIER, amount=Decimal("100"))
        services.respond_dispute(d, self.customer, agree=True)
        self.assertFalse(Compensation.objects.filter(dispute=d).exists())

    def test_idle_correction(self):
        """Спір про простій: перевізник вимагає доплату — коригування +; замовник — зменшення, не більше нарахованого."""
        d = self.open(reason=Dispute.Reason.IDLE, role=Dispute.Role.CARRIER, amount=Decimal("700"))
        services.respond_dispute(d, self.customer, agree=True)
        c = d.compensation
        self.assertEqual((c.kind, c.payer, c.amount), (C.Kind.IDLE, C.Payer.CUSTOMER, Decimal("700.00")))
        self.assertEqual(c.withheld_amount, Decimal("0.00"))
        self.assertEqual(comp.finance_info(Trip.objects.get(pk=self.trip.pk))["idle_correction"], Decimal("700.00"))

        trip2 = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=4)  # 4 год 35 хв на вивантаженні
        invoiced = comp._invoiced_idle(trip2)
        self.assertGreater(invoiced, 0)
        d2 = services.open_dispute(trip2, trip2.order.customer, Dispute.Role.CUSTOMER, Dispute.Reason.IDLE,
                                   "Машина приїхала не у свій слот", claim_amount=Decimal("99999"))
        services.respond_dispute(d2, trip2.carrier, agree=True)
        c2 = d2.compensation
        self.assertEqual((c2.payer, c2.amount, c2.invoiced_idle), (C.Payer.CARRIER, invoiced, invoiced))
        self.assertEqual(c2.calc["correction"], f"{-invoiced}")

    def test_operator_decision_accepted_by_silence(self):
        d = self.open()
        services.resolve_dispute(d, "Задовольнити", self.operator, amount=Decimal("1500"))
        Dispute.objects.filter(pk=d.pk).update(acceptance_due_at=timezone.now() - datetime.timedelta(days=1))
        services.accept_overdue_decisions()
        c = Compensation.objects.get(dispute=d)
        self.assertEqual((c.state, c.amount), (C.State.SETTLEMENT, Decimal("1500.00")))
        self.assertEqual(comp.accept_overdue_settlements(), 0)  # строк ще не минув
        Compensation.objects.filter(pk=c.pk).update(settlement_due_at=timezone.now() - datetime.timedelta(minutes=1))
        self.assertEqual(comp.accept_overdue_settlements(), 1)
        c.refresh_from_db()
        self.assertEqual(c.state, C.State.SIGNED)
        self.assertTrue(c.accepted_by_silence)

    def test_demo_command(self):
        call_command("load_demo_payments", stdout=io.StringIO())
        Trip.objects.filter(allocation__order__number=1042, seq=3).update(unloaded_t=Decimal("25.02"))
        call_command("load_demo_compensations", stdout=io.StringIO())
        c = Compensation.objects.get(trip__allocation__order__number=1042, trip__seq=3)
        self.assertEqual(c.state, C.State.SETTLEMENT)
        self.assertIsNotNone(c.customer_signed_at)
        self.assertIsNone(c.carrier_signed_at)
        self.assertEqual(c.amount, Decimal("1224.00"))  # (0,28 − 0,127) т × 8 000 (ціна з setUp)
        call_command("load_demo_compensations", stdout=io.StringIO())  # повторно — без дубліката
        self.assertEqual(Compensation.objects.filter(trip__allocation__order__number=1042, trip__seq=3).count(), 1)
