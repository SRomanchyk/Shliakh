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
Переадресація: доплата — погоджена доплата за зміну маршруту й простій на попередній точці відомі
одразу після погодження, тож резервуються окремою сумою (TripPayment.redirect_reserved): разом із
фрахтом, якщо резерву ще не було, або додатковим резервом (reserve_redirect). Плата платформи — ні.
Поки за рейсом відкрито спір, заморожено лише суму вимог (Trip.disputed_amount, не більше резерву),
а не весь резерв (ПС-8). Поки виплат немає, це лише показ у «Фінансах» і рахунках.
Точка підключення банку (ескроу) — функція reserve().
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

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
    if allocation.own_fleet:
        # власний транспорт: без фрахту, плати платформи, оплати простою й доплат (рішення 30.12.2026)
        zero = Decimal("0.00")
        return {"weight_t": weight, "final": final, "freight": zero, "fee_per_t": zero, "percent": None,
                "freight_weight_t": weight, "commission": zero, "total": zero,
                "idle_hours": idle_time(trip)["over_hours"], "idle": zero, "idle_final": True,
                "redirect": zero, "own_fleet": True}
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
            "idle_hours": idle["over_hours"], "idle": idle["amount"], "idle_final": idle["final"],
            # переадресація: доплата — окремо від total (резервується окремою сумою), без плати платформи
            "redirect": redirect_total(trip), "own_fleet": False}


# --- переадресація: доплата -------------------------------------------------------------------
# Погоджена доплата за переадресацію чи переїзд і простій понад норму на попередній точці (розділ 2.5)
# платяться перевізнику як частина фрахту: окремими рядками в рахунку на фрахт, з ПДВ так само, як фрахт.
# Плата платформи від них не нараховується: вона рахується з тонн, а не з фрахту (рішення 29.12.2026).
# Доплата за тонну — за тією самою вагою, що й фрахт (після приймання), до того — за тоннами з запиту.

def applied_route_changes(trip: Trip) -> list:
    """Виконані переадресації й переїзди рейсу, за якими є доплата чи простій (бере prefetch, якщо є)."""
    from trips.models import TripChangeRequest as R

    return sorted((r for r in trip.change_requests.all()
                   if r.kind in R.ROUTE_KINDS and r.state == R.State.APPROVED and r.applied_at is not None
                   and (r.has_surcharge or r.idle_amount)), key=lambda r: (r.applied_at, r.pk))


def _num(v: Decimal) -> str:
    from orders.models import num

    return num(v).replace(".", ",")


def redirect_lines(trip: Trip) -> list[dict]:
    """Рядки «доплата за зміну маршруту» й «простій на попередній точці»: description, quantity, unit,
    price, total (Decimal)."""
    from trips.redirect_services import surcharge_tonnes

    result = []
    reqs = applied_route_changes(trip)
    if not reqs:
        return result
    tonnes = freight_weight(trip) if trip.unloaded_t is not None else surcharge_tonnes(trip)
    for r in reqs:
        kind = r.get_kind_display().lower()
        new = r.changes[0]["new"] if r.changes else ""
        old = r.changes[0]["old"] if r.changes else ""
        doc = f" за додатковою угодою № {r.addendum_number}" if r.addendum_number else ""
        if r.has_surcharge:
            if r.surcharge_unit == r.SurchargeUnit.PER_T:
                quantity, unit = tonnes or Decimal(0), "т"
            else:
                quantity, unit = Decimal(1), "рейс"
            result.append({
                "description": f"Доплата за зміну маршруту ({kind}){doc}, нова точка: {new}, ТТН № {trip.ttn_number}"[:300],
                "quantity": quantity, "unit": unit, "price": r.surcharge_rate,
                "total": money(r.surcharge_rate * quantity), "kind": "surcharge", "request": r.pk,
            })
        if r.idle_amount:
            terms = trip.allocation  # умови договору-заявки (узгодження, хвиля 5)
            rate = terms.loading_idle_rate if r.stage == r.Stage.LOADING else terms.unloading_idle_rate
            result.append({
                "description": (f"Простій понад норму на попередній точці ({old}) до зміни маршруту ({kind}): "
                                f"{_num(r.idle_hours or Decimal(0))} год, ТТН № {trip.ttn_number}")[:300],
                "quantity": r.idle_hours or Decimal(0), "unit": "год", "price": rate,
                "total": money(r.idle_amount), "kind": "idle", "request": r.pk,
            })
    return result


def redirect_total(trip: Trip) -> Decimal:
    return sum((line["total"] for line in redirect_lines(trip)), Decimal("0.00"))


def redirect_to_reserve(trip: Trip, total: Decimal | None = None) -> Decimal:
    """Скільки доплати ще не зарезервовано (0 — усе в резерві або доплати немає)."""
    payment = payment_of(trip)
    total = redirect_total(trip) if total is None else total
    reserved = payment.redirect_reserved if payment else Decimal(0)
    return max(total - reserved, Decimal("0.00"))


def can_reserve_redirect(trip: Trip) -> bool:
    """Додатковий резерв доплати: основний резерв уже є, рейс не скасовано, частина доплати не в резерві."""
    return (trip.status != Trip.Status.CANCELLED and payment_of(trip) is not None
            and redirect_to_reserve(trip) > 0)


@transaction.atomic
def reserve_redirect(trip: Trip, user=None) -> tuple[TripPayment, Decimal]:
    """Замовник резервує погоджену доплату за зміну маршруту (окремою сумою поверх резерву фрахту).
    Повертає резерв і щойно зарезервовану суму."""

    trip = Trip.objects.select_for_update().select_related("allocation__order").get(pk=trip.pk)
    payment = payment_of(trip)
    if trip.allocation.own_fleet:
        raise ValidationError("Свій транспорт: доплати й резерв не потрібні.")
    if payment is None:
        raise ValidationError("Спершу зарезервуйте оплату рейсу — доплата зарезервується разом із нею.")
    if trip.status == Trip.Status.CANCELLED:
        raise ValidationError("Рейс скасовано — резерв не потрібен.")
    delta = redirect_to_reserve(trip)
    if delta <= 0:
        raise ValidationError("Доплату за зміну маршруту вже зарезервовано.")
    try:
        get_gateway().reserve(f"{trip.ttn_number}/доплата", delta, payer=user)
    except IntegrationError as exc:
        raise ValidationError(f"Банк не зарезервував доплату: {exc}") from exc
    payment.redirect_reserved += delta
    payment.redirect_reserved_at = timezone.now()
    payment.save(update_fields=["redirect_reserved", "redirect_reserved_at"])
    return payment, delta


AWAITING, RESERVED, PAID, REFUND, NOT_NEEDED = "awaiting", "reserved", "paid", "refund", "not_needed"
DISPUTE = "dispute"
OWN = "own"  # власний транспорт: оплати немає
STATUS_DISPLAY = {
    AWAITING: "Очікує резерву",
    RESERVED: "У резерві",
    DISPUTE: "Спір — заморожено суму вимоги",
    PAID: "Виплачено перевізнику",
    REFUND: "Повертається замовнику",
    NOT_NEEDED: "Рейс скасовано",
    OWN: "Свій транспорт — без оплати",
}


def status(trip: Trip) -> tuple[str, object]:
    """Стан оплати й час виплати (якщо виплачено)."""
    payment = payment_of(trip)
    if trip.status == Trip.Status.CANCELLED:
        return (REFUND if payment else NOT_NEEDED), None
    if trip.allocation.own_fleet:
        return OWN, None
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
        and not trip.allocation.own_fleet  # власний транспорт: резерв не потрібен
        and trip.allocation.contract_status == Allocation.ContractStatus.SIGNED
        and payment_of(trip) is None
        and not _in_month_invoice(trip)  # місячний акт платформи: плата вже в рахунку за місяць
    )


def _in_month_invoice(trip: Trip) -> bool:
    """Місячний акт платформи: плату платформи за доставлений рейс без резерву вже виставлено рахунком
    за місяць (billing/statements.py) — резерв її вдруге не бере."""
    if trip.status != Trip.Status.DELIVERED:
        return False
    from .statements import in_month_invoice

    return in_month_invoice(trip)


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
    if trip.allocation.own_fleet:
        raise ValidationError("Свій транспорт: резерв оплати й плата платформи не потрібні.")
    if trip.allocation.contract_status != Allocation.ContractStatus.SIGNED:
        raise ValidationError("Спершу обидві сторони мають підписати договір-заявку.")
    if _in_month_invoice(trip):  # місячний акт платформи
        raise ValidationError("Плату платформи за цей рейс уже виставлено в рахунку за місяць — резерв не потрібен.")
    a = amounts(trip)
    # переадресація: доплата — якщо до резерву вже погоджено зміну маршруту з доплатою, вона резервується
    # разом із фрахтом, але окремою сумою (redirect_reserved), щоб «Фінанси» показували її окремо
    redirect = a["redirect"]
    try:
        get_gateway().reserve(str(trip.ttn_number), a["total"] + redirect, payer=user)
    except IntegrationError as exc:
        raise ValidationError(f"Банк не зарезервував оплату: {exc}") from exc
    return TripPayment.objects.create(
        trip=trip, fee_per_t=a["fee_per_t"], reserved_amount=a["total"], reserved_by=user,
        redirect_reserved=redirect, redirect_reserved_at=timezone.now() if redirect else None,
    )
