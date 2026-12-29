"""Гроші рейсу: фрахт, плата платформи, резерв і виплата.

Суми не зберігаються, а рахуються з даних рейсу: ставка частини замовлення × вага
(фактична на вивантаженні, до того — планова) або ставка за рейс. Плату платформи сплачує
замовник понад фрахт; перевізник отримує фрахт повністю. Плата — грн за тонну ваги рейсу
(PLATFORM_FEE_PER_T, рішення 29.12.2026), так само й для ставки за рейс; індивідуальний тариф
замовника на період (пільговий перший місяць тощо) — billing.tariffs. Ставка береться на сьогодні,
а з резервом фіксується. У коді й API вона зветься
commission (історична назва): рейси, зарезервовані до 29.12.2026, рахуються відсотком від фрахту.
Виплата перевізнику настає, коли гроші в резерві й одержувач підписав приймання.
Простій понад норму (trips.services.idle_time) у резерв не входить: резерв робиться до рейсу, коли
простій невідомий. Замовник доплачує його понад резерв за рахунком на фрахт (окремий рядок);
плата платформи на простій не нараховується.
Поки за рейсом відкрито спір, заморожено лише суму вимог (Trip.disputed_amount, не більше резерву),
а не весь резерв (ПС-8). Поки виплат немає, це лише показ у «Фінансах» і рахунках.
Точка підключення банку (ескроу) — функція reserve().
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from integrations.bank import get_gateway
from integrations.base import IntegrationError
from orders.models import Allocation, Order
from trips.compensation import freight_weight  # компенсації: вага для фрахту (ПС-14)
from trips.models import Trip
from trips.services import idle_time

from . import tariffs
from .models import TripPayment

CENT = Decimal("0.01")


def money(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def current_fee_per_t(company_id=None, cache: dict | None = None) -> Decimal:
    """Ставка грн/т на сьогодні: тариф компанії-замовника або загальна."""
    return tariffs.fee_for(company_id, cache=cache)


def payment_of(trip: Trip):
    try:
        return trip.payment
    except TripPayment.DoesNotExist:
        return None


def amounts(trip: Trip, fees: dict | None = None) -> dict:
    """Фрахт, плата платформи (commission) й до сплати (total — те, що резервується); final — чи за
    фактичною вагою. fee_per_t — ставка плати, грн/т; percent — лише в старих резервах з відсотком
    (тоді fee_per_t — None). idle — оплата простою понад норму, відома на зараз (idle_final — обидва
    простої вже відомі); її сплачують понад total, без плати платформи.
    fees — кеш ставок на один запит (для довгих списків)."""
    allocation = trip.allocation
    final = trip.unloaded_t is not None
    weight = trip.unloaded_t if final else trip.planned_t
    # компенсації (ПС-14): фрахт за тонну — за вагою, обраною в замовленні (типово — менша з двох);
    # плата платформи — як і досі, за вагою на вивантаженні (weight)
    freight_weight_t = freight_weight(trip) if final else weight
    if allocation.order.rate_unit == Order.RateUnit.PER_T:
        freight = money(allocation.rate * (freight_weight_t or Decimal(0)))
    else:
        freight = money(allocation.rate)
        final = trip.status == Trip.Status.DELIVERED
    payment = payment_of(trip)
    fee_per_t = percent = None
    if payment and payment.fee_per_t is None and payment.commission_percent is not None:
        percent = payment.commission_percent  # резерв до 29.12.2026 — за відсотком від фрахту
        commission = money(freight * percent / 100)
    else:
        fee_per_t = payment.fee_per_t if payment else current_fee_per_t(allocation.order.customer_id, fees)
        commission = money(fee_per_t * (weight or Decimal(0)))
    idle = idle_time(trip)
    return {"weight_t": weight, "final": final, "freight": freight, "fee_per_t": fee_per_t, "percent": percent,
            "freight_weight_t": freight_weight_t,  # компенсації (ПС-14)
            "commission": commission, "total": freight + commission,
            "idle_hours": idle["over_hours"], "idle": idle["amount"], "idle_final": idle["final"]}


AWAITING, RESERVED, PAID, REFUND, NOT_NEEDED = "awaiting", "reserved", "paid", "refund", "not_needed"
DISPUTE = "dispute"
STATUS_DISPLAY = {
    AWAITING: "Очікує резерву",
    RESERVED: "У резерві",
    DISPUTE: "Спір — заморожено суму вимоги",
    PAID: "Виплачено перевізнику",
    REFUND: "Повертається замовнику",
    NOT_NEEDED: "Рейс скасовано",
}


def status(trip: Trip) -> tuple[str, object]:
    """Стан оплати й час виплати (якщо виплачено)."""
    payment = payment_of(trip)
    if trip.status == Trip.Status.CANCELLED:
        return (REFUND if payment else NOT_NEEDED), None
    if not payment:
        return AWAITING, None
    if trip.open_disputes:  # позначка «спір»: заморожено суму вимог (frozen), решта — як звичайно
        return DISPUTE, None
    if trip.signed_consignee_at:
        return PAID, max(payment.reserved_at, trip.signed_consignee_at)
    return RESERVED, None


def frozen(trip: Trip) -> Decimal:
    """Скільки заморожено за відкритими спорами: сума вимог, але не більше резерву (ПС-8)."""
    payment = payment_of(trip)
    if not trip.open_disputes or payment is None:
        return Decimal("0.00")
    return min(money(trip.disputed_amount or Decimal(0)), payment.reserved_amount)


def status_display(trip: Trip, code: str | None = None) -> str:
    """Підпис стану оплати; для спору — з сумою: «Спір — заморожено 1 900,00 грн»."""
    code = code or status(trip)[0]
    if code == DISPUTE:
        amount = frozen(trip)
        if not amount:
            return "Спір — сума вимоги не визначена, резерв не заморожено"
        return f"Спір — заморожено {amount:,.2f} грн".replace(",", " ").replace(".", ",")
    return STATUS_DISPLAY[code]


def can_reserve(trip: Trip) -> bool:
    return (
        trip.status != Trip.Status.CANCELLED
        and trip.allocation.contract_status == Allocation.ContractStatus.SIGNED
        and payment_of(trip) is None
    )


@transaction.atomic
def reserve(trip: Trip, user=None) -> TripPayment:
    """Резерв оплати рейсу замовником через адаптер банку (integrations.bank).

    За замовчуванням адаптер — імітація (резерв завжди успішний); справжній банк вмикається
    налаштуванням INTEGRATION_BANK_BACKEND.
    """
    trip = Trip.objects.select_for_update().select_related("allocation__order").get(pk=trip.pk)
    if payment_of(trip):
        raise ValidationError("Оплату цього рейсу вже зарезервовано.")
    if trip.status == Trip.Status.CANCELLED:
        raise ValidationError("Рейс скасовано — резерв не потрібен.")
    if trip.allocation.contract_status != Allocation.ContractStatus.SIGNED:
        raise ValidationError("Спершу обидві сторони мають підписати договір-заявку.")
    a = amounts(trip)
    try:
        get_gateway().reserve(str(trip.ttn_number), a["total"], payer=user)
    except IntegrationError as exc:
        raise ValidationError(f"Банк не зарезервував оплату: {exc}") from exc
    return TripPayment.objects.create(
        trip=trip, fee_per_t=a["fee_per_t"], reserved_amount=a["total"], reserved_by=user,
    )
