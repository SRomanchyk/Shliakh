"""Дії із замовленням: опублікувати, прийняти пропозицію, підписати договір-заявку.

Підпис — імітація: справжній КЕП і Вчасно ЕДО підключимо після договорів.
Точка підключення — функція sign_contract().
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from integrations import outbox as integration_outbox  # інтеграції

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
    integration_outbox.order_event(order, "order.published")  # інтеграції: подія для облікових систем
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
