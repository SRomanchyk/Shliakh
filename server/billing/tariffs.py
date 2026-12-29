"""Плата платформи для замовника: загальна ставка або індивідуальний тариф компанії на період.

Ставка за замовчуванням — PLATFORM_FEE_PER_T (грн/т). Тариф компанії (CompanyTariff) її замінює на
своєму періоді. Пільговий перший місяць (0 грн/т, рішення 29.12.2026) видається сам при першій
публікації замовлення новою компанією; тривалість — PLATFORM_WELCOME_FREE_MONTHS (0 — пільгу вимкнено).
"""

import datetime
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import CompanyTariff


def default_fee_per_t() -> Decimal:
    return Decimal(str(settings.PLATFORM_FEE_PER_T))


def tariff_on(company_id, on: datetime.date | None = None) -> CompanyTariff | None:
    """Тариф компанії, чинний на дату (за замовчуванням — сьогодні); None — діє загальна ставка."""
    if not company_id:
        return None
    on = on or timezone.localdate()
    return (CompanyTariff.objects.filter(company_id=company_id, valid_from__lte=on)
            .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=on)).order_by("-valid_from", "-id").first())


def fee_for(company_id, on: datetime.date | None = None, cache: dict | None = None) -> Decimal:
    """Ставка грн/т для замовника на дату. cache — словник на один запит, щоб довгі списки рейсів
    не робили окремий запит до бази на кожен рядок."""
    key = (company_id, on)
    if cache is not None and key in cache:
        return cache[key]
    tariff = tariff_on(company_id, on)
    fee = tariff.fee_per_t if tariff else default_fee_per_t()
    if cache is not None:
        cache[key] = fee
    return fee


def grant_welcome(order, user=None) -> CompanyTariff | None:
    """Пільговий перший місяць: створюється, коли замовник уперше публікує замовлення.
    Компаніям, які вже публікували замовлення чи мали пільгу, — нічого."""
    from orders.models import Order  # billing.services уже імпортує orders; тут — без циклу при завантаженні

    months = int(settings.PLATFORM_WELCOME_FREE_MONTHS)
    company = order.customer
    if months <= 0 or CompanyTariff.objects.filter(company=company, welcome=True).exists():
        return None
    if Order.objects.filter(customer=company).exclude(status=Order.Status.DRAFT).exclude(pk=order.pk).exists():
        return None  # не новий замовник
    start = timezone.localdate()
    return CompanyTariff.objects.create(
        company=company, fee_per_t=Decimal(0), valid_from=start,
        valid_to=start + relativedelta(months=months) - datetime.timedelta(days=1),
        welcome=True, note="Пільговий перший місяць для нового замовника", created_by=user,
    )
