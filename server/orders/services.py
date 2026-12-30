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


# --- власний транспорт (рішення 30.12.2026) ----------------------------------------------------
# Замовник, що водночас перевізник, везе частину рейсів свого замовлення власним автопарком. Це частина
# розподілу (Allocation.own_fleet) без пропозиції, договору-заявки, рахунків, резерву й плати платформи;
# рейси (= ТТН), водій, трекінг, черга й талони ваги — як у найманого перевізника.

OWN_FLEET_STATUSES = (Order.Status.PUBLISHED, Order.Status.CONTRACTING, Order.Status.IN_PROGRESS)


def own_allocation(order: Order) -> Allocation | None:
    return order.allocations.filter(own_fleet=True).first()


def _sync_status_after_distribution(order: Order) -> list[int]:
    """Статус замовлення за розподілом: усе розподілено → підпис договорів (або «виконується», якщо всі
    договори підписано), решту нових пропозицій відхилено; є вільні рейси → знову чекає пропозицій.
    Повертає id відхилених пропозицій (для сповіщень)."""
    S = Allocation.ContractStatus
    rejected = []
    if order.free_trips == 0:
        pending = order.offers.filter(status=Offer.Status.PENDING)
        rejected = list(pending.values_list("pk", flat=True))
        pending.update(status=Offer.Status.REJECTED)
        if order.status == Order.Status.PUBLISHED:
            all_signed = not order.allocations.exclude(contract_status=S.SIGNED).exists()
            order.status = Order.Status.IN_PROGRESS if all_signed else Order.Status.CONTRACTING
            order.save(update_fields=["status", "updated_at"])
    elif order.status in (Order.Status.CONTRACTING, Order.Status.IN_PROGRESS):
        order.status = Order.Status.PUBLISHED  # рейси повернулися на ринок
        order.save(update_fields=["status", "updated_at"])
    return rejected


@transaction.atomic
def take_own_trips(order: Order, trips: int) -> tuple[Allocation, list[int]]:
    """Замовник забирає trips вільних рейсів під власний транспорт. Повертає частину «свій транспорт» і
    id пропозицій, відхилених через те, що обсяг розподілено."""
    from fleet.models import Trailer

    order = Order.objects.select_for_update().select_related("customer").get(pk=order.pk)
    if order.status not in OWN_FLEET_STATUSES:
        raise ValidationError(
            "Своїм транспортом можна везти лише опубліковане й не закрите замовлення; "
            f"а замовлення №{order.number} — «{order.get_status_display()}»."
        )
    customer = order.customer
    if not customer.is_carrier:
        raise ValidationError(
            f"{customer} не має ролі «перевізник»: щоб везти своїм транспортом, потрібен власний автопарк. "
            "Зверніться до оператора платформи, щоб додати роль."
        )
    if not Trailer.objects.filter(carrier=customer, body=order.body, is_active=True).exists():
        raise ValidationError(
            f"У вашому автопарку немає причепа типу «{order.get_body_display()}». Додайте його в «Автопарку»: "
            "субпідрядники заборонені, везти можна лише власним транспортом."
        )
    if not isinstance(trips, int) or trips < 1:
        raise ValidationError({"trips": ["Вкажіть кількість рейсів — ціле число від 1."]})
    if trips > order.free_trips:
        raise ValidationError({"trips": [f"Вільних рейсів у замовленні: {order.free_trips}."]})
    allocation = own_allocation(order)
    if allocation is None:
        if order.allocations.filter(carrier=customer).exists():  # не буває: на своє замовлення пропозицій немає
            raise ValidationError("Ваша компанія вже має частину цього замовлення як перевізник.")
        allocation = Allocation(
            order=order, carrier=customer, own_fleet=True, trips=trips, rate=0,
            # договору немає: рейси плануються одразу (Trip.clean перевіряє лише «підписано»)
            contract_status=Allocation.ContractStatus.SIGNED, signed_at=timezone.now(),
        )
    else:
        allocation.trips += trips
    allocation.full_clean()
    allocation.save()
    rejected = _sync_status_after_distribution(order)
    return allocation, rejected


@transaction.atomic
def release_own_trips(allocation: Allocation, trips: int) -> Allocation | None:
    """Повернути на ринок trips невикористаних (ще не запланованих) власних рейсів. Якщо частина спорожніла
    й рейсів за нею не було — вона видаляється (повертає None)."""
    allocation = Allocation.objects.select_for_update().select_related("order").get(pk=allocation.pk)
    order = Order.objects.select_for_update().get(pk=allocation.order_id)
    if not allocation.own_fleet:
        raise ValidationError("Повернути на ринок можна лише рейси власного транспорту.")
    if order.status in Order.CLOSED:
        raise ValidationError(f"Замовлення №{order.number} {order.get_status_display().lower()}.")
    unused = allocation.trips - allocation.used_trips
    if not isinstance(trips, int) or trips < 1:
        raise ValidationError({"trips": ["Вкажіть кількість рейсів — ціле число від 1."]})
    if trips > unused:
        raise ValidationError({"trips": [f"Невикористаних власних рейсів: {unused}. Заплановані рейси спершу "
                                         "скасуйте."]})
    allocation.trips -= trips
    if allocation.trips == 0 and not allocation.trips_set.exists():
        allocation.delete()
        allocation = None
    else:
        # 0 рейсів лишається, якщо за частиною є скасовані рейси (ТТН не видаляються)
        allocation.save(update_fields=["trips"])
    _sync_status_after_distribution(order)
    return allocation
