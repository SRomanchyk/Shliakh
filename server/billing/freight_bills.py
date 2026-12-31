"""Рахунок і акт на фрахт з вибраних ТТН (рішення Сергія 31.12.2026, хвиля 6: гроші й документи).

Як працює
---------
- Перевізник (керівник, логіст чи бухгалтер — посади з правом «суми»; диспетчер ні) вибирає доставлені ТТН
  ОДНОГО замовника, ще не включені в чинний документ, і одним натисканням формує рахунок на фрахт і акт
  виконаних робіт. Одна ТТН = один рядок; кожна ТТН — лише в одному чинному документі (умовний унікальний
  ключ у базі + блокування рейсів при формуванні).
- Окремі рахунки на фрахт за кожен рейс більше не формуються (billing/invoices.py виставляє лише рахунок на
  послуги платформи). Старі рахунки на фрахт за рейс лишаються історичними документами.
- Суми рядка — ті самі, що в billing.services.amounts: фрахт (за тонну — за вагою, обраною в замовленні,
  ПС-14), простій понад норму на завантаженні й вивантаженні (окремі колонки), доплати за зміну маршруту,
  а також підписані до формування акти коригування простою за спорами. Ставки — з ПДВ, якщо перевізник
  платник ПДВ; ПДВ виділяється із загальної суми документа (20/120).
- Номери рахунку й акта — свої ряди перевізника на рік (FreightBillCounter, select_for_update — без гонок і
  пропусків). Ряд рахунків продовжує номери старих рахунків на фрахт перевізника за цей рік, щоб номери
  рахунків не повторювались. Реквізити сторін — знімок у момент формування.

Які ТТН можна вибрати (правила)
-------------------------------
- рейс доставлено (статус «Доставлено») і одержувач підписав приймання (акт приймання — ним звільняється
  резерв); без підпису одержувача — не можна: обсяг послуги ще не підтверджено;
- за рейсом немає відкритого спору — заборона (сума ще може змінитись; після рішення за спором — можна);
- непідписаний акт коригування простою — можна, з попередженням: після підпису він стане коригуванням
  до цього документа;
- рейси «свій транспорт» — ні (там немає договору, рахунку й акта);
- усі ТТН — одного замовника; перевізник — компанія користувача.

Після формування
----------------
- Замовник (керівник чи бухгалтер — право «резерв», як для інших фінансових документів) підписує акт
  (імітація КЕП) або пише зауваження — перевізник отримує сповіщення.
- Перевізник може анулювати документ до підпису акта (стан «очікує підпису» чи «є зауваження»): документ
  лишається в історії з позначкою «анульовано», а його ТТН знову доступні для вибору. Підписаний — ні:
  зміни після підпису — коригуванням (billing/corrections.py).
- Резерв і виплата перевізнику за актом приймання одержувача — без змін (цей акт — бухгалтерський документ
  між сторонами, на рух грошей він не впливає, доки не підключено банк).
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max, Prefetch, Q
from django.utils import timezone

from audit.services import log
from orders.models import Order
from trips.models import Trip

from . import invoices, services
from .models import FreightBill, FreightBillCounter, FreightBillLine, Invoice
from .words import amount_in_words

ZERO = Decimal("0.00")
S = FreightBill.State
OPEN_STATES = (S.ISSUED, S.OBJECTED)  # ще можна підписати / анулювати


# --- Нумерація ----------------------------------------------------------------------------------------

def next_number(company_id: int, kind: str, year: int) -> int:
    """Наступний № рахунку чи акта перевізника на рік. Викликати в транзакції, що зберігає документ: рядок
    лічильника заблоковано до її кінця, відкат не лишає пропуску. Ряд рахунків починається після старих
    рахунків на фрахт перевізника за цей рік (Invoice), щоб номери не повторювались."""
    with transaction.atomic():
        floor = 0
        if kind == FreightBillCounter.Kind.INVOICE:
            floor = Invoice.objects.filter(issuer_id=company_id, year=year).aggregate(m=Max("seq"))["m"] or 0
        FreightBillCounter.objects.get_or_create(company_id=company_id, kind=kind, year=year,
                                                 defaults={"last": floor})
        counter = FreightBillCounter.objects.select_for_update().get(company_id=company_id, kind=kind, year=year)
        counter.last += 1
        counter.save(update_fields=["last"])
        return counter.last


# --- Які ТТН можна вибрати ----------------------------------------------------------------------------

def active_line(trip: Trip) -> FreightBillLine | None:
    """Чинний рядок ТТН (документ не анульовано). Бере prefetch trip.active_bill_lines, якщо є."""
    cached = getattr(trip, "active_bill_lines", None)
    if cached is not None:
        return cached[0] if cached else None
    return FreightBillLine.objects.filter(trip=trip, active=True).select_related("bill").first()


def active_lines_prefetch() -> Prefetch:
    """Prefetch для списків: trip.active_bill_lines — чинний рядок (0 або 1) з документом."""
    return Prefetch("freight_bill_lines", queryset=FreightBillLine.objects.filter(active=True).select_related("bill"),
                    to_attr="active_bill_lines")


def blocked_reason(trip: Trip) -> str:
    """Чому ТТН не можна включити в рахунок і акт; порожньо — можна."""
    if trip.allocation.own_fleet:
        return "Свій транспорт: рахунок і акт не формуються."
    if trip.status != Trip.Status.DELIVERED or trip.delivered_at is None:
        return "Рейс ще не доставлено."
    if not trip.signed_consignee_at:
        return "Одержувач ще не підписав приймання."
    if trip.open_disputes:
        return "За рейсом відкрито спір: дочекайтесь рішення."
    if active_line(trip) is not None:
        return "ТТН уже в іншому рахунку й акті."
    return ""


def warnings(trip: Trip) -> list[str]:
    """Попередження, що не забороняють формування."""
    from trips.models import Compensation as C

    result = []
    if any(c.kind == C.Kind.IDLE and c.state in (C.State.CLAIM, C.State.SETTLEMENT) for c in trip.compensations.all()):
        result.append("Акт коригування простою ще не підписано: після підпису він стане коригуванням до документа.")
    return result


def candidates(carrier_ids, params=None):
    """Доставлені ТТН перевізника, ще не включені в чинний рахунок і акт (свій транспорт — ні). Параметри:
    customer — id замовника, order — № замовлення, date_from / date_to — дата ТТН (РРРР-ММ-ДД), q — № ТТН."""
    from django.utils.dateparse import parse_date

    params = params or {}
    qs = (Trip.objects.filter(allocation__carrier_id__in=carrier_ids, allocation__own_fleet=False,
                              status=Trip.Status.DELIVERED)
          .exclude(freight_bill_lines__active=True))
    if str(params.get("customer") or "").isdigit():
        qs = qs.filter(allocation__order__customer_id=int(params["customer"]))
    if str(params.get("order") or "").isdigit():
        qs = qs.filter(allocation__order__number=int(params["order"]))
    for key, lookup in (("date_from", "date__gte"), ("date_to", "date__lte")):
        try:
            value = parse_date(str(params.get(key) or ""))
        except ValueError:
            value = None
        if value:
            qs = qs.filter(**{lookup: value})
    q = " ".join(str(params.get("q") or "").split())[:60]
    if q:
        qs = qs.filter(Q(ttn_number__icontains=q) | Q(platform_code__icontains=q))
    return (qs.select_related("allocation__order__customer", "allocation__order__loading_point",
                              "allocation__order__unloading_point", "allocation__carrier", "payment")
            .prefetch_related("compensations", "change_requests", "queue_visits", active_lines_prefetch())
            .order_by("allocation__order__customer__name", "date", "id"))


# --- Рядок ---------------------------------------------------------------------------------------------

def _route(order) -> str:
    return f"{order.loading_point.name} — {order.unloading_point.name}"


def line_values(trip: Trip) -> dict:
    """Суми й описи рядка за поточними даними рейсу (те саме, що billing.services.amounts)."""
    from . import corrections  # коригування імпортує цей модуль лише в функціях

    order, allocation = trip.allocation.order, trip.allocation
    a = services.amounts(trip)
    route = _route(order)
    if order.rate_unit == Order.RateUnit.PER_T:
        quantity, unit = a["freight_weight_t"] or Decimal(0), "т"
    else:
        quantity, unit = Decimal(1), "рейс"
    idle = invoices.idle_lines(trip)
    redirect = invoices._redirect_snapshot(trip)
    adjust = [corrections._act_line(c) for c in corrections.signed_idle_acts(trip)]
    adjust_total = sum((Decimal(x["total"]) for x in adjust), ZERO)
    total = a["freight"] + idle["idle_total"] + idle["unloading_idle_total"] + redirect["redirect_total"] + adjust_total
    return {
        "ttn_number": trip.ttn_number, "trip_date": trip.date, "delivered_on": timezone.localdate(trip.delivered_at),
        "order_number": order.number, "contract_number": allocation.contract_number or "", "route": route[:300],
        "cargo": order.cargo_name[:200],
        "description": (f"Послуги з перевезення вантажу «{order.cargo_name}» автомобільним транспортом за маршрутом "
                        f"{route}, ТТН № {trip.ttn_number} від {trip.date:%d.%m.%Y}"
                        + (f", договір-заявка № {allocation.contract_number}" if allocation.contract_number else "")
                        )[:500],
        "quantity": quantity, "unit": unit, "price": allocation.rate, "weight_t": a["freight_weight_t"],
        "freight": a["freight"], **idle, **redirect, "adjust_lines": adjust, "adjust_total": adjust_total,
        "total": total,
    }


# --- Формування ----------------------------------------------------------------------------------------

def create(carrier, trip_ids, user=None, on=None) -> FreightBill:
    """Формує рахунок і акт на фрахт перевізника carrier з вибраних ТТН. ValidationError — з поясненням,
    яка ТТН і чому не підходить. on — дата документа (типово сьогодні; інша — лише для демо-даних)."""
    from notifications import events as notify
    from trips.models import TripEvent

    ids = sorted({int(x) for x in trip_ids or [] if str(x).isdigit()})
    if not ids:
        raise ValidationError("Виберіть хоча б одну ТТН.")
    try:
        with transaction.atomic():
            trips = list(Trip.objects.select_for_update(of=("self",)).filter(pk__in=ids)
                         .select_related("allocation__order__customer", "allocation__order__loading_point",
                                         "allocation__order__unloading_point", "allocation__carrier")
                         .order_by("date", "id"))
            if len(trips) != len(ids):
                raise ValidationError("Деякі ТТН не знайдено.")
            foreign = [t.ttn_number for t in trips if t.allocation.carrier_id != carrier.pk]
            if foreign:
                raise ValidationError(f"Рахунок і акт формує перевізник лише за своїми ТТН: {', '.join(foreign)}.")
            customers = {t.allocation.order.customer_id for t in trips}
            if len(customers) > 1:
                raise ValidationError("Усі ТТН мають бути одного замовника: рахунок і акт виставляються одному платнику.")
            problems = [f"{t.ttn_number} — {reason}" for t in trips if (reason := blocked_reason(t))]
            if problems:
                raise ValidationError("Ці ТТН не можна включити: " + "; ".join(problems))
            customer = trips[0].allocation.order.customer
            values = [line_values(t) for t in trips]
            date = on or timezone.localdate()
            total = sum((v["total"] for v in values), ZERO)
            vat_payer = bool(carrier.is_vat_payer)
            inv_seq = next_number(carrier.pk, FreightBillCounter.Kind.INVOICE, date.year)
            act_seq = next_number(carrier.pk, FreightBillCounter.Kind.ACT, date.year)
            bill = FreightBill.objects.create(
                carrier=carrier, customer=customer, year=date.year, invoice_seq=inv_seq,
                invoice_number=f"{inv_seq}/{date:%y}", act_seq=act_seq, act_number=f"А-{act_seq}/{date:%y}",
                date=date, period_from=min(t.date for t in trips), period_to=max(t.date for t in trips),
                tonnes=sum((v["weight_t"] or Decimal(0) for v in values), Decimal(0)),
                freight_total=sum((v["freight"] for v in values), ZERO),
                idle_total=sum((v["idle_total"] + v["unloading_idle_total"] for v in values), ZERO),
                redirect_total=sum((v["redirect_total"] for v in values), ZERO),
                adjust_total=sum((v["adjust_total"] for v in values), ZERO),
                total=total, vat=invoices.vat_of(total, vat_payer), vat_payer=vat_payer,
                created_by=user if getattr(user, "is_authenticated", False) else None,
                **invoices.snapshot_requisites(carrier, customer),
            )
            FreightBillLine.objects.bulk_create([
                FreightBillLine(bill=bill, trip=t, position=i, **v) for i, (t, v) in enumerate(zip(trips, values), 1)
            ])
            now = timezone.now()
            TripEvent.objects.bulk_create([
                TripEvent(trip=t, kind=TripEvent.Kind.NOTE, at=now, created_by=bill.created_by,
                          note=f"ТТН увійшла в рахунок на фрахт № {bill.invoice_number} і акт № {bill.act_number}"[:300])
                for t in trips
            ])
            log(user, "freight_bill_created", bill,
                f"Сформовано рахунок № {bill.invoice_number} і акт № {bill.act_number} для {customer}: "
                f"{len(trips)} ТТН, {bill.total} грн", company=carrier)
            _outbox(bill)
            notify.freight_bill_issued(bill, actor=user)
            return bill
    except IntegrityError as exc:  # паралельний запит щойно включив ту саму ТТН
        raise ValidationError("Деякі ТТН щойно включено в інший рахунок і акт. Оновіть список і спробуйте ще раз.") \
            from exc


def _outbox(bill: FreightBill) -> None:
    """Інтеграції: «рахунок виставлено» для облікових систем сторін (відправку вимкнено)."""
    from integrations import outbox

    outbox.emit([bill.carrier_id, bill.customer_id], outbox.Event.INVOICE_ISSUED, {
        "invoice": {"id": bill.id, "kind": "freight_bill", "number": bill.invoice_number, "act_number": bill.act_number,
                    "date": bill.date, "total": bill.total, "trip_ids": [ln.trip_id for ln in bill.lines.all()]},
    })


# --- Підпис, зауваження, анулювання ------------------------------------------------------------------

@transaction.atomic
def sign(bill: FreightBill, user) -> FreightBill:
    from notifications import events as notify

    bill = FreightBill.objects.select_for_update().get(pk=bill.pk)
    if bill.state not in OPEN_STATES:
        raise ValidationError("Акт уже підписано або документ анульовано.")
    bill.state, bill.signed_at, bill.signed_by = S.SIGNED, timezone.now(), user
    bill.save(update_fields=["state", "signed_at", "signed_by"])
    log(user, "freight_bill_signed", bill, f"Замовник підписав акт № {bill.act_number} (рахунок № {bill.invoice_number})",
        company=bill.customer)
    notify.freight_bill_signed(bill, actor=user)
    return bill


@transaction.atomic
def object_to(bill: FreightBill, user, text: str) -> FreightBill:
    from notifications import events as notify

    text = " ".join(str(text or "").split())[:2000]
    if len(text) < 5:
        raise ValidationError("Опишіть зауваження: що саме не так (ТТН, вага, ставка, простій…).")
    bill = FreightBill.objects.select_for_update().get(pk=bill.pk)
    if bill.state not in OPEN_STATES:
        raise ValidationError("Зауваження можна заявити лише до підпису акта.")
    bill.state, bill.objection, bill.objected_at = S.OBJECTED, text, timezone.now()
    bill.save(update_fields=["state", "objection", "objected_at"])
    log(user, "freight_bill_objected", bill, f"Зауваження до акта № {bill.act_number}: {text}"[:500],
        company=bill.customer)
    notify.freight_bill_objected(bill, actor=user)
    return bill


@transaction.atomic
def cancel(bill: FreightBill, user, reason: str = "") -> FreightBill:
    """Перевізник анулює документ до підпису акта: ТТН повертаються до вибору, документ лишається в історії."""
    from notifications import events as notify
    from trips.models import TripEvent

    reason = " ".join(str(reason or "").split())[:300]
    bill = FreightBill.objects.select_for_update().get(pk=bill.pk)
    if bill.state not in OPEN_STATES:
        raise ValidationError("Анулювати можна лише до підпису акта замовником; після підпису — коригування.")
    bill.state, bill.cancelled_at, bill.cancel_reason = S.CANCELLED, timezone.now(), reason
    bill.cancelled_by = user if getattr(user, "is_authenticated", False) else None
    bill.save(update_fields=["state", "cancelled_at", "cancelled_by", "cancel_reason"])
    trip_ids = list(bill.lines.values_list("trip_id", flat=True))
    bill.lines.update(active=False)
    TripEvent.objects.bulk_create([
        TripEvent(trip_id=tid, kind=TripEvent.Kind.NOTE, at=bill.cancelled_at, created_by=bill.cancelled_by,
                  note=(f"Рахунок № {bill.invoice_number} і акт № {bill.act_number} анульовано перевізником — "
                        "ТТН знову можна включити в рахунок")[:300])
        for tid in trip_ids
    ])
    log(user, "freight_bill_cancelled", bill,
        f"Анульовано рахунок № {bill.invoice_number} і акт № {bill.act_number}" + (f": {reason}" if reason else ""),
        company=bill.carrier)
    notify.freight_bill_cancelled(bill, actor=user)
    return bill


# --- Показ ---------------------------------------------------------------------------------------------

def bills_for(company_ids):
    return (FreightBill.objects.filter(Q(carrier_id__in=company_ids) | Q(customer_id__in=company_ids))
            .select_related("carrier", "customer"))


def brief(bill: FreightBill) -> dict:
    return {
        "id": bill.id, "invoice_number": bill.invoice_number, "act_number": bill.act_number, "date": bill.date,
        "carrier": {"id": bill.carrier_id, "name": str(bill.carrier)},
        "customer": {"id": bill.customer_id, "name": str(bill.customer)},
        "period_from": bill.period_from, "period_to": bill.period_to,
        "trips_count": bill.lines_count if hasattr(bill, "lines_count") else bill.lines.count(),
        "tonnes": bill.tonnes, "freight_total": bill.freight_total, "idle_total": bill.idle_total,
        "redirect_total": bill.redirect_total, "adjust_total": bill.adjust_total,
        "total": bill.total, "vat": bill.vat, "vat_payer": bill.vat_payer,
        "state": bill.state, "state_display": bill.get_state_display(),
        "signed_at": bill.signed_at, "objection": bill.objection, "objected_at": bill.objected_at,
        "cancelled_at": bill.cancelled_at, "cancel_reason": bill.cancel_reason,
    }


def link(line: FreightBillLine | None) -> dict | None:
    """Коротко для «Фінансів», картки рейсу й реєстру ТТН: у якому документі ТТН."""
    if line is None:
        return None
    bill = line.bill
    return {"id": bill.id, "invoice_number": bill.invoice_number, "act_number": bill.act_number, "date": bill.date,
            "state": bill.state, "state_display": bill.get_state_display()}


def _line_dict(ln: FreightBillLine) -> dict:
    return {
        "position": ln.position, "trip_id": ln.trip_id, "ttn_number": ln.ttn_number, "trip_date": ln.trip_date,
        "delivered_on": ln.delivered_on, "order_number": ln.order_number, "contract_number": ln.contract_number,
        "route": ln.route, "cargo": ln.cargo, "description": ln.description, "quantity": ln.quantity, "unit": ln.unit,
        "price": ln.price, "weight_t": ln.weight_t, "freight": ln.freight,
        "idle_loading": {"hours": ln.idle_hours, "price": ln.idle_price, "total": ln.idle_total},
        "idle_unloading": {"hours": ln.unloading_idle_hours, "price": ln.unloading_idle_price,
                           "total": ln.unloading_idle_total},
        "idle_total": ln.idle_sum, "redirect_lines": ln.redirect_lines, "redirect_total": ln.redirect_total,
        "adjust_lines": ln.adjust_lines, "adjust_total": ln.adjust_total, "total": ln.total,
    }


def requisites(bill: FreightBill) -> tuple[dict, dict]:
    """Реквізити зі знімка; якщо в момент формування в перевізника бракувало IBAN чи банку — один раз
    підхоплюємо поточні, щойно їх внесуть (як у рахунках за рейсом)."""
    issuer = invoices._from_snapshot(bill.issuer_details or {}, ("iban", "bank"))
    payer = invoices._from_snapshot(bill.payer_details or {}, ())
    if not issuer["configured"]:
        current = invoices.company_requisites(bill.carrier)
        if current["configured"]:
            FreightBill.objects.filter(pk=bill.pk).update(issuer_details=invoices._snapshot(current))
            bill.issuer_details = invoices._snapshot(current)
            issuer = current
    return issuer, payer


def document(bill: FreightBill) -> dict:
    """Усе для друкованих форм рахунку й акта."""
    from .corrections import brief as correction_brief

    issuer, payer = requisites(bill)
    lines = list(bill.lines.order_by("position"))
    corrections = list(bill.corrections.select_related("freight_bill", "trip").order_by("created_at", "id"))
    return {
        **brief(bill),
        "trips_count": len(lines),
        "issuer": issuer, "payer": payer,
        "lines": [_line_dict(ln) for ln in lines],
        "total_in_words": amount_in_words(bill.total),
        "vat_in_words": amount_in_words(bill.vat) if bill.vat_payer else "",
        "signed_by": (bill.signed_by.get_full_name() or bill.signed_by.email) if bill.signed_by_id else "",
        "created_at": bill.created_at,
        "corrections": [correction_brief(c) for c in corrections],
    }


def candidate_row(trip: Trip) -> dict:
    a = services.amounts(trip)
    order = trip.allocation.order
    reason = blocked_reason(trip)
    return {
        "id": trip.id, "ttn_number": trip.ttn_number, "date": trip.date,
        "delivered_on": timezone.localdate(trip.delivered_at) if trip.delivered_at else None,
        "order": {"id": order.id, "number": order.number},
        "customer": {"id": order.customer_id, "name": str(order.customer)},
        "route": _route(order), "cargo": order.cargo_name,
        "weight_t": a["freight_weight_t"], "rate": trip.allocation.rate, "rate_suffix": order.rate_suffix,
        "freight": a["freight"], "idle": a["idle"], "redirect": a["redirect"],
        "total": a["freight"] + a["idle"] + a["redirect"],
        "blocked": reason, "warnings": [] if reason else warnings(trip),
    }
