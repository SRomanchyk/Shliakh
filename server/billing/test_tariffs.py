"""Тариф компанії й пільговий перший місяць (рішення 29.12.2026)."""

import datetime
import io
import re
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from orders.models import Order
from trips.models import Trip

from . import invoices, services, tariffs
from .models import CompanyTariff, Invoice

AGRO = "logist@agro-shid.example"  # замовник


@override_settings(PLATFORM_FEE_PER_T="10", PLATFORM_WELCOME_FREE_MONTHS=1)
class TariffTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=9)  # ще в дорозі
        cls.agro = cls.trip.allocation.order.customer

    def setUp(self):
        self.client.force_login(get_user_model().objects.get(email=AGRO))

    def publish_new_order(self):
        order = Order.objects.filter(customer=self.agro).first()
        draft = Order.objects.get(pk=order.pk)
        draft.pk = draft.id = draft.number = None
        draft.status = Order.Status.DRAFT
        draft.save()
        r = self.client.post(reverse("api:order-publish", args=[draft.id]), {}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        return draft

    def make_new_customer(self):
        """Замовник, який ще жодного замовлення не публікував (демо-замовлення — у чернетки)."""
        Order.objects.filter(customer=self.agro).update(status=Order.Status.DRAFT)

    def test_first_publication_grants_free_month_once(self):
        self.make_new_customer()
        self.publish_new_order()
        t = CompanyTariff.objects.get(company=self.agro)
        today = timezone.localdate()
        self.assertEqual((t.fee_per_t, t.welcome, t.valid_from), (Decimal("0.00"), True, today))
        self.assertGreaterEqual(t.valid_to - today, datetime.timedelta(days=27))
        self.assertLess(t.valid_to - today, datetime.timedelta(days=31))
        self.publish_new_order()  # друге замовлення — пільга не повторюється
        self.assertEqual(CompanyTariff.objects.filter(company=self.agro).count(), 1)

    def test_existing_customer_gets_no_free_month(self):
        self.publish_new_order()  # у демо-замовника вже є опубліковані замовлення
        self.assertFalse(CompanyTariff.objects.filter(company=self.agro).exists())

    @override_settings(PLATFORM_WELCOME_FREE_MONTHS=0)
    def test_free_month_can_be_switched_off(self):
        self.make_new_customer()
        self.publish_new_order()
        self.assertFalse(CompanyTariff.objects.filter(company=self.agro).exists())

    def test_tariff_applies_by_period_and_is_frozen_on_reserve(self):
        today = timezone.localdate()
        trip = Trip.objects.get(pk=self.trip.pk)
        self.assertEqual(services.amounts(trip)["fee_per_t"], Decimal("10"))
        CompanyTariff.objects.create(company=self.agro, fee_per_t=Decimal("0"), valid_from=today,
                                     valid_to=today, welcome=True)
        a = services.amounts(trip)
        self.assertEqual((a["fee_per_t"], a["commission"]), (Decimal("0.00"), Decimal("0.00")))
        self.assertEqual(a["total"], a["freight"])
        payment = services.reserve(trip)  # пільга фіксується в резерві
        self.assertEqual(payment.fee_per_t, Decimal("0.00"))
        CompanyTariff.objects.all().delete()  # пільга скінчилась — зарезервований рейс не дорожчає
        self.assertEqual(services.amounts(Trip.objects.get(pk=trip.pk))["commission"], Decimal("0.00"))

    def test_later_period_wins_and_past_period_ignored(self):
        today = timezone.localdate()
        CompanyTariff.objects.create(company=self.agro, fee_per_t=Decimal("8"), valid_from=today - datetime.timedelta(days=60))
        CompanyTariff.objects.create(company=self.agro, fee_per_t=Decimal("5"), valid_from=today - datetime.timedelta(days=5))
        CompanyTariff.objects.create(company=self.agro, fee_per_t=Decimal("1"), valid_from=today - datetime.timedelta(days=90),
                                     valid_to=today - datetime.timedelta(days=1))
        self.assertEqual(tariffs.fee_for(self.agro.id), Decimal("5.00"))
        self.assertEqual(tariffs.fee_for(None), Decimal("10"))

    def test_finance_shows_current_tariff(self):
        today = timezone.localdate()
        data = self.client.get(reverse("api:finance")).json()
        self.assertEqual((data["fee_per_t"], data["fee_until"]), (10, None))
        CompanyTariff.objects.create(company=self.agro, fee_per_t=Decimal("0"), valid_from=today,
                                     valid_to=today + datetime.timedelta(days=30), welcome=True,
                                     note="Пільговий перший місяць для нового замовника")
        data = self.client.get(reverse("api:finance")).json()
        self.assertEqual((data["fee_per_t"], data["fee_until"]), (0, (today + datetime.timedelta(days=30)).isoformat()))
        self.assertTrue(data["fee_note"])

    def test_free_trip_invoice_is_zero_and_marked(self):
        today = timezone.localdate()
        CompanyTariff.objects.create(company=self.agro, fee_per_t=Decimal("0"), valid_from=today, welcome=True)
        trip = Trip.objects.get(pk=self.trip.pk)
        services.reserve(trip)
        Trip.objects.filter(pk=trip.pk).update(unloaded_t=Decimal("24.8"), status=Trip.Status.DELIVERED,
                                               delivered_at=timezone.now(), signed_consignee_at=timezone.now())
        invoices.issue_invoices(Trip.objects.get(pk=trip.pk))
        inv = Invoice.objects.get(trip=trip, kind=Invoice.Kind.COMMISSION)
        self.assertEqual((inv.total, inv.price, inv.unit), (Decimal("0.00"), Decimal("0.00"), "т"))
        self.assertIn("пільговий тариф", inv.description)


class PublicPricingInSyncTests(TestCase):
    """Сторінка «Тарифи» (web/src/lib/tariff.ts) показує ті самі цифри, що й налаштування сервера
    за замовчуванням: інакше сайт обіцятиме одне, а рахунок покаже інше."""

    def test_public_pricing_matches_server_defaults(self):
        path = Path(settings.BASE_DIR).parent / "web" / "src" / "lib" / "tariff.ts"
        if not path.exists():  # напр. у контейнері сервера без папки кабінетів
            self.skipTest("немає web/src/lib/tariff.ts")
        source = path.read_text(encoding="utf-8")
        page = {k: Decimal(v) for k, v in re.findall(r"export const (\w+) = ([\d.]+);", source)}
        config = (Path(settings.BASE_DIR) / "config" / "settings.py").read_text(encoding="utf-8")
        fee = re.search(r"'PLATFORM_FEE_PER_T', default='([\d.]+)'", config).group(1)
        months = re.search(r"'PLATFORM_WELCOME_FREE_MONTHS', default=(\d+)", config).group(1)
        self.assertEqual(page["FEE_PER_T"], Decimal(fee))
        self.assertEqual(page["WELCOME_FREE_MONTHS"], Decimal(months))
