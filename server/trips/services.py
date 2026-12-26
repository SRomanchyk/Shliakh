"""Перебіг рейсу: прибув → завантажено → прибув на вивантаження → вивантажено.

Ці самі функції викликатиме застосунок водія (Д-2) і кабінети відправника/одержувача
(В-3, О-3). Кожен крок пише подію в журнал рейсу.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from orders.models import Order

from .models import Trip, TripEvent, order_progress

# Норма природної втрати (недостачі) зерна при перевезенні — 0,5 % від обсягу
SHORTAGE_NORM = Decimal("0.005")

S = Trip.Status


def _move(trip: Trip, expected: str, new: str, user=None, note: str = "", at=None) -> Trip:
    if trip.status != expected:
        raise ValidationError(
            f"{trip}: зараз «{trip.get_status_display()}», а цей крок можливий зі статусу "
            f"«{S(expected).label}»."
        )
    trip.status = new
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.STATUS, status=new,
                             at=at or timezone.now(), note=note, created_by=user)
    return trip


@transaction.atomic
def arrive_loading(trip: Trip, user=None, at=None) -> Trip:
    """Водій: «Я на місці» на завантаженні."""
    at = at or timezone.now()
    _move(trip, S.PLANNED, S.LOADING, user, "Прибув на завантаження", at)
    trip.arrived_loading_at = at
    trip.save(update_fields=["status", "arrived_loading_at"])
    return trip


@transaction.atomic
def load(trip: Trip, loaded_t: Decimal, ticket: str = "", user=None, at=None, eta=None) -> Trip:
    """Відправник або водій: «Завантажено» з вагою за талоном. ТТН фіксується."""
    at = at or timezone.now()
    if not loaded_t or loaded_t <= 0:
        raise ValidationError("Вкажіть вагу нетто за талоном зважування.")
    _move(trip, S.LOADING, S.IN_TRANSIT, user, f"Завантажено {loaded_t} т, талон {ticket}".strip(), at)
    trip.loaded_t, trip.loading_ticket = Decimal(loaded_t), ticket
    trip.departed_loading_at, trip.eta_unloading_at = at, eta
    trip.ttn_data = trip.build_ttn()
    trip.save(update_fields=["status", "loaded_t", "loading_ticket", "departed_loading_at",
                             "eta_unloading_at", "ttn_data"])
    return trip


@transaction.atomic
def arrive_unloading(trip: Trip, user=None, at=None) -> Trip:
    at = at or timezone.now()
    _move(trip, S.IN_TRANSIT, S.UNLOADING, user, "Прибув на вивантаження", at)
    trip.arrived_unloading_at = at
    trip.save(update_fields=["status", "arrived_unloading_at"])
    return trip


@transaction.atomic
def deliver(trip: Trip, unloaded_t: Decimal, ticket: str = "", user=None, at=None, damage_note: str = "") -> Trip:
    """Одержувач: приймання за вагою (і, за потреби, зауваження до акта). Може завершити все замовлення."""
    at = at or timezone.now()
    if not unloaded_t or unloaded_t <= 0:
        raise ValidationError("Вкажіть вагу нетто на вивантаженні.")
    unloaded_t = Decimal(unloaded_t)
    note = f"Вивантажено {unloaded_t} т, талон {ticket}".strip()
    if trip.loaded_t and unloaded_t < trip.loaded_t * (1 - SHORTAGE_NORM):
        note += f"; недостача {trip.loaded_t - unloaded_t} т понад норму"
    if damage_note:
        note += "; є зауваження в акті"
    _move(trip, S.UNLOADING, S.DELIVERED, user, note, at)
    trip.unloaded_t, trip.unloading_ticket, trip.delivered_at = unloaded_t, ticket, at
    trip.damage_note = damage_note
    trip.save(update_fields=["status", "unloaded_t", "unloading_ticket", "delivered_at", "damage_note"])
    complete_order_if_done(trip.order)
    return trip


def complete_order_if_done(order: Order) -> bool:
    """Замовлення виконано, коли доставлено весь обсяг з урахуванням норми недостачі
    або всі розподілені рейси доставлено."""
    if order.status != Order.Status.IN_PROGRESS:
        return False
    p = order_progress(order)
    all_trips_done = p["delivered_trips"] >= order.allocated_trips > 0
    if p["delivered_t"] >= order.total_t * (1 - SHORTAGE_NORM) or all_trips_done:
        order.status = Order.Status.COMPLETED
        order.save(update_fields=["status", "updated_at"])
        return True
    return False


def report_delay(trip: Trip, minutes: int, reason: str, user=None) -> TripEvent:
    if trip.status not in Trip.ACTIVE + [S.PLANNED]:
        raise ValidationError("Затримку можна повідомити лише для рейсу, що ще не завершено.")
    if trip.eta_unloading_at:
        trip.eta_unloading_at += datetime.timedelta(minutes=minutes)
        trip.save(update_fields=["eta_unloading_at"])
    return TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.DELAY, at=timezone.now(),
                                    delay_min=minutes, note=reason, created_by=user)


SIGN_SIDES = {
    # сторона: (поле, з якого статусу можна, підпис у журналі)
    "shipper": ("signed_shipper_at", {S.IN_TRANSIT, S.UNLOADING, S.DELIVERED}, "Е-ТТН підписав вантажовідправник"),
    "driver": ("signed_driver_at", {S.IN_TRANSIT, S.UNLOADING, S.DELIVERED}, "Е-ТТН підписав водій"),
    "consignee": ("signed_consignee_at", {S.DELIVERED}, "Е-ТТН і акт приймання підписав вантажоодержувач"),
}


@transaction.atomic
def sign_ttn(trip: Trip, side: str, user=None) -> Trip:
    """Підпис е-ТТН стороною (імітація). Точка підключення Вчасно ЕДО / Дія.Підпис — тут."""
    field, allowed, label = SIGN_SIDES[side]
    if getattr(trip, field):
        raise ValidationError("Ця сторона вже підписала документ.")
    if trip.status not in allowed:
        raise ValidationError(
            "Е-ТТН підписують після завантаження." if side != "consignee"
            else "Одержувач підписує після приймання вантажу."
        )
    at = timezone.now()
    setattr(trip, field, at)
    trip.save(update_fields=[field])
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=at, note=label, created_by=user)
    return trip
