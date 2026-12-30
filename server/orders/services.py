"""Дії із замовленням: опублікувати, прийняти пропозицію, підписати договір-заявку.

Підпис — імітація: справжній КЕП і Вчасно ЕДО підключимо після договорів.
Точка підключення — функція sign_contract().
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Allocation, Offer, Order


def publish(order: Order) -> Order:
    if order.status != Order.Status.DRAFT:
        raise ValidationError(f"Опублікувати можна лише чернетку, а замовлення №{order.number} — «{order.get_status_display()}».")
    order.full_clean()
    # ПС-13 (компенсації): для зерна й олійних без ціни вантажу недостачу не порахувати
    if order.cargo_type.price_required and not order.cargo_price_per_t:
        raise ValidationError({"cargo_price_per_t": [
            f"Для вантажу «{order.cargo_type}» вкажіть ціну вантажу за тонну: без неї не порахувати "
            "компенсацію недостачі."]})
    order.status = Order.Status.PUBLISHED
    order.save(update_fields=["status", "updated_at"])
    return order


@transaction.atomic
def accept_offer(offer: Offer, trips: int | None = None) -> Allocation:
    """Замовник приймає пропозицію повністю або частково (менше рейсів)."""
    offer = Offer.objects.select_for_update().select_related("order").get(pk=offer.pk)
    order = Order.objects.select_for_update().get(pk=offer.order_id)
    if offer.status != Offer.Status.PENDING:
        raise ValidationError(f"Пропозиція вже має статус «{offer.get_status_display()}».")
    if order.status != Order.Status.PUBLISHED:
        raise ValidationError("Приймати пропозиції можна лише в опублікованому замовленні.")
    trips = trips or offer.trips
    if trips > offer.trips:
        raise ValidationError(f"Перевізник пропонував лише {offer.trips} рейсів.")

    allocation = Allocation(
        order=order, carrier=offer.carrier, offer=offer, trips=trips, rate=offer.rate,
        contract_number=f"{order.number}-{order.allocations.count() + 1}",
    )
    allocation.full_clean()
    allocation.save()
    offer.status = Offer.Status.ACCEPTED
    offer.save(update_fields=["status"])

    if order.free_trips == 0:
        # Обсяг розподілено: решту пропозицій відхиляємо, переходимо до підпису договорів
        order.offers.filter(status=Offer.Status.PENDING).update(status=Offer.Status.REJECTED)
        order.status = Order.Status.CONTRACTING
        order.save(update_fields=["status", "updated_at"])
    return allocation


@transaction.atomic
def sign_contract(allocation: Allocation, side: str) -> Allocation:
    """Підпис договору-заявки стороною: 'customer' або 'carrier' (імітація КЕП)."""
    allocation = Allocation.objects.select_for_update().select_related("order").get(pk=allocation.pk)
    if allocation.order.status in Order.CLOSED:
        raise ValidationError(
            f"Замовлення №{allocation.order.number} {allocation.order.get_status_display().lower()}: "
            "договір-заявку вже не підписують."
        )
    S = Allocation.ContractStatus
    if side == "customer" and allocation.contract_status == S.DRAFT:
        allocation.contract_status = S.SIGNED_CUSTOMER
    elif side == "carrier" and allocation.contract_status == S.SIGNED_CUSTOMER:
        allocation.contract_status = S.SIGNED
        allocation.signed_at = timezone.now()
    else:
        raise ValidationError(
            "Спершу підписує замовник, потім перевізник."
            if side == "carrier" else "Замовник уже підписав цей договір."
        )
    allocation.save(update_fields=["contract_status", "signed_at"])

    order = allocation.order
    all_signed = not order.allocations.exclude(contract_status=S.SIGNED).exists()
    if order.status == Order.Status.CONTRACTING and all_signed:
        order.status = Order.Status.IN_PROGRESS
        order.save(update_fields=["status", "updated_at"])
    return allocation


# --- Зміна вікна завантаження (рішення 29.12.2026, хвиля 3) ----------------------------------

WINDOW_FIELDS = ("date_from", "date_to", "loading_time_from", "loading_time_to")


@transaction.atomic
def change_window(order: Order, values: dict, reason: str) -> dict:
    """Замовник змінює вікно завантаження: дати й/або години. Окрема дія з причиною (крім чернетки).

    values — нові значення з WINDOW_FIELDS (відсутній ключ — без змін; порожні години — «без годин»).
    Рейс, ще не завантажений, не може лишитися поза новим періодом: спершу перенесіть чи скасуйте його.
    Повертає {"old": …, "new": …, "dates_changed", "hours_changed", "trips": [рейси, яких це стосується]}.
    Сповіщення й журнал — у шарі API."""
    from trips.models import Trip  # рейси залежать від замовлень, а не навпаки

    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status in Order.CLOSED:
        raise ValidationError(f"Замовлення №{order.number} {order.get_status_display().lower()}: вікно вже не змінюють.")
    reason = " ".join(str(reason or "").split())
    if order.status != Order.Status.DRAFT and len(reason) < 5:
        raise ValidationError({"reason": ["Вкажіть причину зміни: її побачать перевізники й водії."]})
    old = {f: getattr(order, f) for f in WINDOW_FIELDS}
    old_display = order.loading_window_display
    for f in WINDOW_FIELDS:
        if f in values:
            value = values[f]
            setattr(order, f, None if value in (None, "") else value)
    for f in ("date_from", "date_to"):
        if getattr(order, f) is None:
            raise ValidationError({f: ["Вкажіть дату."]})
    order.full_clean()
    new = {f: getattr(order, f) for f in WINDOW_FIELDS}
    dates_changed = (old["date_from"], old["date_to"]) != (new["date_from"], new["date_to"])
    hours_changed = (old["loading_time_from"], old["loading_time_to"]) != \
        (new["loading_time_from"], new["loading_time_to"])
    if not (dates_changed or hours_changed):
        raise ValidationError("Вікно завантаження не змінилося.")

    waiting = list(Trip.objects.filter(allocation__order=order, status=Trip.Status.PLANNED)
                   .select_related("driver").order_by("date", "seq"))
    outside = [t for t in waiting if not (order.date_from <= t.date <= order.date_to)]
    if outside:
        listed = ", ".join(f"{t.ttn_number} ({t.date:%d.%m})" for t in outside[:5])
        raise ValidationError(
            f"Рейси {listed} заплановано на дати поза новим вікном: спершу перенесіть чи скасуйте їх."
        )
    order.save(update_fields=[*WINDOW_FIELDS, "updated_at"])
    return {"old": old_display, "new": order.loading_window_display, "reason": reason,
            "dates_changed": dates_changed, "hours_changed": hours_changed, "trips": waiting}
