"""Фінанси: замовник (З-5) — фрахт, комісія, резерви; перевізник (Р-4) — виплати й резерв.

Простій понад норму показується окремо: він не входить у резерв (резерв робиться до рейсу)
і доплачується замовником понад резерв за рахунком на фрахт, без комісії платформи.

Переадресація: доплата — погоджена доплата за зміну маршруту й простій на попередній точці показуються
окремо (redirect) і резервуються окремою сумою (redirect_reserved; кнопка «Зарезервувати доплату»)."""

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from audit.services import log
from companies import roles as perm
from billing import services as billing
from billing import tariffs
from billing import corrections  # коригування рахунків (хвиля 6)
from billing import freight_bills  # рахунок і акт на фрахт з вибраних ТТН
from notifications import events as notify
from trips import compensation  # компенсації (задача 2.7)
from trips.models import Trip

from . import access, filters
from .pagination import page_of

TRIPS = Trip.objects.select_related(
    "allocation__order__customer", "allocation__carrier", "payment",
).prefetch_related(
    "queue_visits",  # черга: простій від слоту без запиту на рейс
    "compensations",  # компенсації — одним запитом
    "change_requests",  # переадресація: доплата — погоджені зміни маршруту одним запитом
    "invoice_corrections__invoice",  # коригування рахунків (хвиля 6) — одним запитом
    "invoice_corrections__freight_bill",
    "invoices",  # старі рахунки на фрахт за рейс — посилання в колонці «Рахунки»
    freight_bills.active_lines_prefetch(),  # у якому рахунку й акті на фрахт ТТН
).order_by("-date", "-id")


def _row(trip: Trip, as_customer: bool, fees: dict | None = None) -> dict:
    a = billing.amounts(trip, fees)
    code, paid_at = billing.status(trip)
    payment = billing.payment_of(trip)
    order = trip.allocation.order
    row = {
        "id": trip.id,
        "ttn_number": trip.ttn_number,
        "date": trip.date,
        "trip_status": trip.status,
        "trip_status_display": trip.get_status_display(),
        "order": {"id": order.id, "number": order.number},
        "partner": ("Свій транспорт" if trip.allocation.own_fleet
                    else str(trip.allocation.carrier if as_customer else order.customer)),
        "own_fleet": trip.allocation.own_fleet,  # власний транспорт: без фрахту й плати платформи
        "weight_t": a["weight_t"],
        "final": a["final"],
        "rate": None if trip.allocation.own_fleet else trip.allocation.rate,
        "rate_suffix": order.rate_suffix,
        "freight": a["freight"],
        "idle": a["idle"],  # простій понад норму: доплата понад резерв
        "idle_hours": a["idle_hours"],
        "idle_final": a["idle_final"],
        "status": code,
        "status_display": billing.status_display(trip, code),
        "frozen": billing.frozen(trip),  # спір: заморожено лише суму вимог, а не весь резерв (ПС-8)
        "disputes_open": trip.open_disputes,
        "reserved_at": payment.reserved_at if payment else None,
        "paid_at": paid_at,
        # компенсації (задача 2.7): утримано / до виплати / повернення — лише показ, без руху грошей
        "compensation": compensation.finance_info(trip),
        # переадресація: доплата — погоджена доплата за зміну маршруту й простій на попередній точці
        "redirect": a["redirect"],
        "redirect_reserved": payment.redirect_reserved if payment else Decimal("0.00"),
        # коригування рахунків (хвиля 6): різниця до виставлених рахунків — до повернення / до доплати
        "correction": corrections.finance_info(trip, as_customer),
        # рахунок і акт на фрахт, куди увійшла ТТН (None — ще не в рахунку); старий рахунок на фрахт за рейс
        "freight_bill": freight_bills.link(freight_bills.active_line(trip)),
        "legacy_freight_invoice": any(i.kind == "freight" for i in trip.invoices.all()),
    }
    if not as_customer and not trip.allocation.own_fleet and row["freight_bill"] is None:
        row["bill_blocked"] = freight_bills.blocked_reason(trip)  # порожньо — можна включити в рахунок
    if as_customer:
        row |= {"redirect_to_reserve": billing.redirect_to_reserve(trip, a["redirect"]),
                "can_reserve_redirect": billing.can_reserve_redirect(trip)}
    if as_customer:  # плату платформи сплачує замовник; перевізнику вона ні до чого
        row |= {
            "commission": a["commission"],  # плата платформи, грн
            "fee_per_t": a["fee_per_t"],
            "percent": a["percent"],  # лише в старих резервах з відсотком
            "total": a["total"],
            "reserved_amount": payment.reserved_amount if payment else None,
            "can_reserve": billing.can_reserve(trip),
        }
    return row


# Рейси, що не скасовані: їхній простій доплачується за рахунком на фрахт
LIVE = {billing.AWAITING, billing.RESERVED, billing.DISPUTE, billing.PAID}
PAY_STATUSES = {billing.AWAITING, billing.RESERVED, billing.DISPUTE, billing.PAID, billing.REFUND,
                billing.OWN}  # власний транспорт — окрема вкладка, без сум


def _sum(items, key, statuses):
    return sum((a[key] or Decimal(0) for code, a in items if code in statuses), Decimal(0))


def _section(request, trips, as_customer: bool):
    """Рядки однієї сторони (замовник/перевізник) з фільтрами запиту.

    Підсумки й лічильники рахуються по ВСІХ рейсах фільтра (дати, пошук), а не лише по сторінці;
    вкладка стану оплати (?pay=) звужує тільки рядки. Стан і суми рахує billing — ті самі правила,
    що в рахунках, тому підрахунок у Python, а не в базі (тисячі рейсів — десятки мілісекунд).
    """
    params = request.query_params
    fees = {}  # ставки плати платформи на цей запит: один запит до бази на замовника, а не на рядок
    computed = []  # (рейс, стан оплати, суми)
    for t in filters.filter_trips(trips, params, with_status=False):
        code = billing.status(t)[0]
        if code == billing.NOT_NEEDED:
            continue
        a = billing.amounts(t, fees)
        a["frozen"] = billing.frozen(t)
        payment = billing.payment_of(t)
        if as_customer:
            a["reserved_amount"] = payment.reserved_amount if payment else None
        # переадресація: доплата — у резерві й ще не зарезервовано
        a["redirect_reserved"] = payment.redirect_reserved if payment else Decimal(0)
        # коригування рахунків (хвиля 6): плюс — до доплати, мінус — до повернення
        corr = corrections.finance_info(t, as_customer)
        a["correction_topup"] = corr["topup"] if corr else Decimal(0)
        a["correction_refund"] = corr["refund"] if corr else Decimal(0)
        a["redirect_to_reserve"] = max(a["redirect"] - a["redirect_reserved"], Decimal(0))
        computed.append((t, code, a))
    if not computed and not trips.exclude(status=Trip.Status.CANCELLED, payment__isnull=True).exists():
        return None  # у цій ролі грошей ще немає — розділ не показуємо

    items = [(code, a) for _, code, a in computed]
    if as_customer:
        totals = {
            "awaiting": _sum(items, "total", {billing.AWAITING}),
            "reserved": _sum(items, "reserved_amount", {billing.RESERVED, billing.DISPUTE}),
            "frozen": _sum(items, "frozen", {billing.DISPUTE}),  # з резерву — лише суми вимог у спорах
            "paid": _sum(items, "total", {billing.PAID}),
            "commission": _sum(items, "commission", {billing.RESERVED, billing.DISPUTE, billing.PAID}),
            "idle": _sum(items, "idle", LIVE),
            # переадресація: доплата — разом, у резерві, ще треба зарезервувати
            "redirect": _sum(items, "redirect", LIVE),
            "redirect_reserved": _sum(items, "redirect_reserved", LIVE),
            "redirect_awaiting": _sum(items, "redirect_to_reserve", LIVE),
        }
    else:
        totals = {
            "awaiting": _sum(items, "freight", {billing.AWAITING}),
            "reserved": _sum(items, "freight", {billing.RESERVED, billing.DISPUTE}),
            "frozen": _sum(items, "frozen", {billing.DISPUTE}),
            "paid": _sum(items, "freight", {billing.PAID}),
            "idle": _sum(items, "idle", LIVE),
            "redirect": _sum(items, "redirect", LIVE),  # переадресація: доплата
            "redirect_reserved": _sum(items, "redirect_reserved", LIVE),
        }
    # коригування рахунків (хвиля 6): разом до доплати й до повернення за коригуваннями
    totals |= {"correction_topup": _sum(items, "correction_topup", PAY_STATUSES),
               "correction_refund": _sum(items, "correction_refund", PAY_STATUSES)}
    counts = {code: 0 for code in PAY_STATUSES}
    for code, _ in items:
        counts[code] += 1

    wanted = {p for p in (params.get("pay") or "").split(",") if p in PAY_STATUSES}
    rows = [t for t, code, _ in computed if not wanted or code in wanted]
    page, meta = page_of(request, rows)
    section = {"rows": [_row(t, as_customer, fees) for t in (rows if page is None else page)],
               "totals": totals, "counts": counts}
    if meta:
        section |= meta
    return section


def _fee_info(ids: set[int]) -> dict:
    """Ставка плати платформи для компанії користувача на сьогодні; fee_until і fee_note — якщо діє
    індивідуальний тариф (напр. пільговий перший місяць)."""
    tariff = tariffs.tariff_on(next(iter(ids))) if len(ids) == 1 else None
    if not tariff:
        return {"fee_per_t": tariffs.default_fee_per_t(), "fee_until": None, "fee_note": ""}
    return {"fee_per_t": tariff.fee_per_t, "fee_until": tariff.valid_to, "fee_note": tariff.note}


@api_view(["GET"])
def finance(request):
    """З-5 / Р-4. Параметри: side=customer|carrier (лише одна сторона), pay=awaiting,reserved,…,
    date_from, date_to, q (як у рейсах), limit/offset — сторінки рядків (без них — усі рядки)."""
    access.require(request.user, perm.MONEY)  # диспетчер «Фінансів» не бачить (рішення 28.12.2026)
    ids = access.company_ids(request.user)
    side = request.query_params.get("side")
    data = {**_fee_info(ids), "customer": None, "carrier": None}
    if side in (None, "", "customer"):
        data["customer"] = _section(request, TRIPS.filter(allocation__order__customer_id__in=ids), True)
    if side in (None, "", "carrier"):
        # власний транспорт — лише в розділі замовника (та сама компанія), без повтору в розділі перевізника
        data["carrier"] = _section(request, TRIPS.filter(allocation__carrier_id__in=ids, allocation__own_fleet=False),
                                   False)
    if data["customer"] and not access.can(request.user, perm.RESERVE):  # резервує керівник або бухгалтер
        for row in data["customer"]["rows"]:
            row["can_reserve"] = False
            row["can_reserve_redirect"] = False  # переадресація: доплата
    return Response(data)


@api_view(["POST"])
def reserve(request, pk):
    """Замовник резервує оплату рейсу (імітація банку; справжній ескроу — після договору з банком)."""
    access.require_writable(request.user)
    trip = get_object_or_404(
        Trip.objects.filter(allocation__order__customer_id__in=access.company_ids(request.user)), pk=pk,
    )
    access.require(request.user, perm.RESERVE)
    try:
        with transaction.atomic():
            payment = billing.reserve(trip, request.user)
            extra = (f"; доплата за зміну маршруту {payment.redirect_reserved} грн окремо"
                     if payment.redirect_reserved else "")  # переадресація: доплата
            log(request.user, "payment_reserved", trip,
                f"Зарезервовано оплату рейсу ТТН {trip.ttn_number}: {payment.reserved_amount} грн "
                f"(фрахт і плата платформи {payment.fee_per_t} грн/т{extra})", company=trip.allocation.order.customer)
            notify.payment_reserved(trip, payment, billing.amounts(trip)["freight"], request.user)
    except DjangoValidationError as e:
        raise ValidationError({"detail": e.messages[0]}) from e
    trip = TRIPS.get(pk=pk)
    return Response(_row(trip, True))


# --- переадресація: доплата ---------------------------------------------------------------------

@api_view(["POST"])
def reserve_redirect(request, pk):
    """Замовник резервує погоджену доплату за зміну маршруту (окремою сумою поверх резерву фрахту)."""
    access.require_writable(request.user)
    trip = get_object_or_404(
        Trip.objects.filter(allocation__order__customer_id__in=access.company_ids(request.user)), pk=pk,
    )
    access.require(request.user, perm.RESERVE)
    try:
        with transaction.atomic():
            payment, delta = billing.reserve_redirect(trip, request.user)
            log(request.user, "payment_reserved", trip,
                f"Зарезервовано доплату за зміну маршруту рейсу ТТН {trip.ttn_number}: {delta} грн "
                f"(разом доплати в резерві {payment.redirect_reserved} грн)", company=trip.allocation.order.customer)
            notify.redirect_reserved(trip, delta, request.user)
    except DjangoValidationError as e:
        raise ValidationError({"detail": e.messages[0]}) from e
    trip = TRIPS.get(pk=pk)
    return Response(_row(trip, True))
