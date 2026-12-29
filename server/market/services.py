"""Ринок для перевізника: доступні замовлення за фільтрами і сповіщення за збереженими пошуками.

Сповіщення — не частіше ніж раз на годину на один пошук: нове замовлення в межах години лише
рахується (`pending`) і згадується в наступному сповіщенні або в зведенні `manage.py market_digest`
(запускати раз на годину планувальником; без нього накопичене піде з наступним новим замовленням).
"""

import datetime
import logging

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from companies.models import Membership

from . import filters
from .models import SavedSearch

logger = logging.getLogger(__name__)

NOTIFY_EVERY = datetime.timedelta(hours=1)
MAX_SEARCHES_PER_USER = 20


def orders_for(user, params):
    """Доступні замовлення перевізника за фільтрами — той самий набір для списку, карти й пошуків."""
    from api.actions import market_orders, with_free_trips  # api залежить від market, не навпаки
    from api.filters import filter_orders

    qs = filter_orders(with_free_trips(market_orders(user)), params, with_status=False)
    return filters.apply(qs, params)


def _active_searches():
    """Пошуки зі сповіщенням у працівників, які ще працюють у компанії-перевізнику."""
    working = Membership.objects.filter(user=OuterRef("user"), company=OuterRef("company"), is_active=True,
                                        user__is_active=True, company__is_carrier=True)
    return SavedSearch.objects.filter(Exists(working), notify=True).select_related("user", "company")


def order_published(order) -> int:
    """Нове опубліковане замовлення → сповістити власників пошуків, під які воно підходить.
    Повертає, скільки сповіщень надіслано (без накопичених)."""
    from notifications import events

    sent = 0
    now = timezone.now()
    for search in _active_searches():
        try:
            if not orders_for(search.user, search.params).filter(pk=order.pk).exists():
                continue
        except Exception:  # noqa: BLE001 — зіпсований пошук не має ламати публікацію замовлення
            logger.exception("Збережений пошук %s не вдалося перевірити", search.pk)
            continue
        if search.last_notified_at and now - search.last_notified_at < NOTIFY_EVERY:
            search.pending += 1
            search.pending_order = order
            search.save(update_fields=["pending", "pending_order"])
            continue
        events.market_match(search, order, earlier=search.pending)
        search.last_notified_at, search.pending, search.pending_order = now, 0, None
        search.save(update_fields=["last_notified_at", "pending", "pending_order"])
        sent += 1
    return sent


def order_published_later(order) -> None:
    """Після успішного збереження публікації (відкат — без сповіщень). Збій не ламає відповідь."""
    transaction.on_commit(lambda: order_published(order), robust=True)


def send_digest() -> int:
    """Зведення: пошуки з накопиченими замовленнями, по яких минула година від останнього сповіщення."""
    from notifications import events

    now = timezone.now()
    sent = 0
    for search in _active_searches().filter(pending__gt=0):
        if search.last_notified_at and now - search.last_notified_at < NOTIFY_EVERY:
            continue
        # Замовлення могли вже розібрати: рахуємо, скільки з пошуку відкрито зараз
        still_open = orders_for(search.user, search.params).count()
        events.market_digest(search, search.pending, still_open)
        search.last_notified_at, search.pending, search.pending_order = now, 0, None
        search.save(update_fields=["last_notified_at", "pending", "pending_order"])
        sent += 1
    return sent
