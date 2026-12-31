"""Реквізити сторін фіксуються в рахунку в момент виставлення (рішення 28.12.2026).

Якщо компанія згодом змінить IBAN, банк чи адресу, виставлений рахунок показує ті реквізити,
що були на момент виставлення; новий рахунок — уже нові.
"""

import importlib
import io
from decimal import Decimal

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from companies.models import Company
from orders.models import Order
from trips.models import Trip

from . import invoices
from .legacy_testing import issue_legacy_freight_invoice
from .models import Invoice

AGRO = "logist@agro-shid.example"        # замовник (платник)
PT = "dispatch@pivdentrans.example"      # перевізник (виставник рахунку на фрахт)

PLATFORM = {
    "PLATFORM_LEGAL_NAME": "ТОВ «Тест-Платформа»", "PLATFORM_CODE": "12345678",
    "PLATFORM_ADDRESS": "м. Київ, вул. Тестова, 1", "PLATFORM_IBAN": "UA213223130000026007233566001",
    "PLATFORM_BANK": "АТ «Тестбанк»",
}
NEW_IBAN = "UA903052992990004149123456789"


@override_settings(PLATFORM_FEE_PER_T="10", **PLATFORM)
class InvoiceRequisitesSnapshotTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=1)

    def setUp(self):
        # Демо-рахунки виставлені без налаштувань платформи — виставляємо рахунки рейсу наново
        self.trip.invoices.all().delete()
        invoices.issue_invoices(self.trip)
        issue_legacy_freight_invoice(self.trip)  # старий рахунок на фрахт за рейс (історичний документ)
        self.freight = self.trip.invoices.get(kind=Invoice.Kind.FREIGHT)
        self.commission = self.trip.invoices.get(kind=Invoice.Kind.COMMISSION)
        self.carrier = self.trip.allocation.carrier
        self.customer = self.trip.allocation.order.customer

    def doc(self, kind, email=AGRO):
        self.client.force_login(get_user_model().objects.get(email=email))
        r = self.client.get(reverse("api:trip-invoice", args=[self.trip.id, kind]))
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_snapshot_saved_on_issue(self):
        d = self.freight.issuer_details
        self.assertEqual(d["name"], str(self.carrier))
        self.assertEqual((d["code"], d["iban"], d["bank"], d["address"]),
                         (self.carrier.code, self.carrier.iban, self.carrier.bank_name, self.carrier.legal_address))
        self.assertEqual(set(d), set(invoices.SNAPSHOT_FIELDS))
        self.assertEqual(self.freight.payer_details["code"], self.customer.code)
        self.assertEqual(self.commission.issuer_details["code"], "12345678")
        self.assertEqual(self.commission.issuer_details["iban"], PLATFORM["PLATFORM_IBAN"])

    def test_company_change_does_not_touch_issued_invoice(self):
        old_iban, old_name = self.carrier.iban, str(self.carrier)
        Company.objects.filter(pk=self.carrier.pk).update(iban=NEW_IBAN, bank_name="АТ «Новий банк»",
                                                          legal_address="м. Львів, вул. Нова, 5", name="Перейменовані")
        Company.objects.filter(pk=self.customer.pk).update(legal_address="м. Одеса, вул. Інша, 2")
        d = self.doc("freight")
        self.assertEqual(d["issuer"]["iban"], old_iban)
        self.assertEqual(d["issuer"]["name"], old_name)
        self.assertNotEqual(d["payer"]["address"], "м. Одеса, вул. Інша, 2")
        self.assertTrue(d["issuer"]["configured"])
        # Новий рахунок (інший рейс) — уже з новими реквізитами
        self.trip.invoices.all().delete()
        invoices.issue_invoices(Trip.objects.get(pk=self.trip.pk))
        issue_legacy_freight_invoice(self.trip)
        self.assertEqual(self.doc("freight")["issuer"]["iban"], NEW_IBAN)

    def test_platform_change_does_not_touch_issued_commission(self):
        with override_settings(PLATFORM_IBAN=NEW_IBAN, PLATFORM_LEGAL_NAME="ТОВ «Інша назва»"):
            d = self.doc("commission")
        self.assertEqual(d["issuer"]["iban"], PLATFORM["PLATFORM_IBAN"])
        self.assertEqual(d["issuer"]["name"], PLATFORM["PLATFORM_LEGAL_NAME"])

    def test_incomplete_snapshot_filled_once_when_requisites_appear(self):
        """Не було IBAN у момент виставлення — рахунок не можна було сплатити: коли реквізити з'являються,
        вони фіксуються в рахунку один раз і далі не змінюються."""
        Invoice.objects.filter(pk=self.freight.pk).update(issuer_details={**self.freight.issuer_details, "iban": ""})
        d = self.doc("freight")
        self.assertEqual(d["issuer"]["iban"], self.carrier.iban)  # підхопили поточні
        self.freight.refresh_from_db()
        self.assertEqual(self.freight.issuer_details["iban"], self.carrier.iban)
        Company.objects.filter(pk=self.carrier.pk).update(iban=NEW_IBAN)
        self.assertNotEqual(self.doc("freight")["issuer"]["iban"], NEW_IBAN)

    def test_invoices_report_uses_snapshot(self):
        old_name = str(self.carrier)
        Company.objects.filter(pk=self.carrier.pk).update(name="Перейменовані")
        self.client.force_login(get_user_model().objects.get(email=PT))
        r = self.client.get(reverse("api:report", args=["invoices"]), {"format": "csv"})
        text = b"".join(r.streaming_content).decode("utf-8-sig")
        row = next(line for line in text.splitlines() if f";{self.trip.ttn_number};" in line)
        self.assertIn(old_name, row)
        self.assertNotIn("Перейменовані", row)


@override_settings(PLATFORM_FEE_PER_T="10", **PLATFORM)
class DataMigrationTests(TestCase):
    """Міграції даних для наявних записів (функції міграцій на поточних моделях)."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())

    def test_invoice_snapshots_filled_from_current_requisites(self):
        Invoice.objects.update(issuer_details={}, payer_details={})
        mod = importlib.import_module("billing.migrations.0004_split_idle_requisites")
        mod.fill_snapshots(apps, None)
        for inv in Invoice.objects.select_related("issuer", "payer"):
            self.assertEqual(inv.payer_details["code"], inv.payer.code)
            self.assertEqual(inv.payer_details["name"], str(inv.payer))
            if inv.issuer_id:
                self.assertEqual(inv.issuer_details["iban"], inv.issuer.iban)
                self.assertEqual(inv.issuer_details["name"], str(inv.issuer))
            else:
                self.assertEqual(inv.issuer_details["code"], "12345678")

    def test_old_idle_terms_copied_to_unloading(self):
        Order.objects.update(loading_free_hours=Decimal("2.5"), loading_idle_rate=Decimal(420),
                             unloading_free_hours=Decimal(3), unloading_idle_rate=Decimal(0))
        mod = importlib.import_module("orders.migrations.0008_split_idle_terms")
        mod.copy_to_unloading(apps, None)
        self.assertFalse(Order.objects.exclude(unloading_free_hours=Decimal("2.5")).exists())
        self.assertFalse(Order.objects.exclude(unloading_idle_rate=Decimal(420)).exists())
