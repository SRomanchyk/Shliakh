"""Місячний акт наданих послуг платформи замовнику й рахунок за місяць.

Як це співвідноситься з рахунками за рейс (без подвійного нарахування)
-----------------------------------------------------------------------
1. Нараховує плату платформи лише рахунок на послуги платформи за рейсом (Invoice kind=commission):
   він виставляється сам, коли рейс доставлено, з тоннами й ставкою, зафіксованими в резерві (або чинними
   на день доставки, якщо резерву не було). Сума більше не змінюється.
2. Місячний акт — первинний документ для бухгалтерії замовника: він ЗВОДИТЬ рахунки за рейсами місяця
   й нічого не нараховує вдруге. Кожен рядок акта посилається на один рахунок за рейсом, і цей зв'язок
   унікальний (PlatformActLine.invoice — OneToOne): один рейс потрапляє рівно в один акт.
   Разом в акті = сума цих рахунків.
3. Оплата: якщо рейс зарезервовано, плата платформи вже в резерві (резерв = фрахт + плата платформи),
   рядок позначено «сплачено через резерв». Рахунок за місяць виставляється лише на рядки без резерву
   (due_total) і замінює для них окремі рахунки за рейсом як вимогу оплати. Щоб не сплатити двічі,
   рейс, плата за який уже в рахунку за місяць, більше не можна зарезервувати (billing.services.can_reserve).
4. Рейси «свій транспорт» рахунків не мають (рішення 30.12.2026), тож і в акт не входять.
5. Місяць рядка — дата рахунку за рейсом (день доставки за Києвом). Якщо рахунок за рейсом з'явився
   вже після закриття місяця (довиставлено пізніше), він потрапить в акт наступного закриття — не губиться
   й не дублюється.

Закриття місяця: команда `manage.py close_platform_month --month YYYY-MM` (Планувальник Windows) або кнопка
оператора в адмінці. Повторне закриття того самого місяця нічого не дублює. Номер акта й рахунку за місяць —
свій ряд на рік, лічильник у базі без гонок (StatementCounter, select_for_update).

Акт підписує замовник (керівник або бухгалтер, імітація КЕП) або він вважається прийнятим, якщо за
PLATFORM_ACT_ACCEPT_DAYS днів не підписано й не заявлено зауважень.
"""

import datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from companies.models import Company
from trips.models import Trip

from . import services, tariffs
from .invoices import (
    PLATFORM_REQUIRED, _from_snapshot, _snapshot, company_requisites, issue_invoices, platform_is_vat_payer,
    platform_requisites, vat_of,
)
from .models import Invoice, PlatformAct, PlatformActLine, StatementCounter
from .words import amount_in_words

MONTHS = ["січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень", "вересень",
          "жовтень", "листопад", "грудень"]
MONTHS_GEN = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня",
              "жовтня", "листопада", "грудня"]


# --- Місяць ---------------------------------------------------------------------------------------------

def parse_month(value: str) -> datetime.date:
    """«2027-03» → 1 березня 2027. Помилка — ValidationError з поясненням."""
    try:
        year, month = (int(x) for x in str(value).strip().split("-"))
        return datetime.date(year, month, 1)
    except (TypeError, ValueError):
        raise ValidationError("Місяць має бути у форматі РРРР-ММ, напр. 2027-03.") from None


def month_end(period: datetime.date) -> datetime.date:
    nxt = (period.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return nxt - datetime.timedelta(days=1)


def previous_month(today: datetime.date | None = None) -> datetime.date:
    today = today or timezone.localdate()
    return (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)


def period_title(period: datetime.date) -> str:
    return f"{MONTHS[period.month - 1]} {period.year}"


def _start_of(day: datetime.date) -> datetime.datetime:
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


# --- Номери ---------------------------------------------------------------------------------------------

def next_number(kind: str, year: int) -> int:
    """Наступний номер документа платформи за рік. Викликати в транзакції, що зберігає документ:
    рядок лічильника заблоковано до її кінця, відкат не лишає пропуску."""
    with transaction.atomic():
        StatementCounter.objects.get_or_create(kind=kind, year=year)
        counter = StatementCounter.objects.select_for_update().get(kind=kind, year=year)
        counter.last += 1
        counter.save(update_fields=["last"])
        return counter.last


# --- Рядки ----------------------------------------------------------------------------------------------

def ensure_trip_invoices(last_day: datetime.date, customer_id=None) -> int:
    """Довиставляє рахунки за рейсами, доставленими до кінця дня last_day, у яких їх ще немає
    (напр. збій при доставці). Свій транспорт — ні. Повертає кількість рейсів, яким виставлено."""
    qs = (Trip.objects.filter(status=Trip.Status.DELIVERED, delivered_at__lt=_start_of(last_day + datetime.timedelta(days=1)),
                              allocation__own_fleet=False)
          .exclude(invoices__kind=Invoice.Kind.COMMISSION))
    if customer_id:
        qs = qs.filter(allocation__order__customer_id=customer_id)
    count = 0
    for trip in qs:
        if issue_invoices(trip):
            count += 1
    return count


def pending_invoices(last_day: datetime.date, customer_id=None):
    """Рахунки на послуги платформи до кінця місяця, що ще не ввійшли в жоден акт."""
    qs = Invoice.objects.filter(kind=Invoice.Kind.COMMISSION, date__lte=last_day, platform_act_line__isnull=True,
                                trip__allocation__own_fleet=False)
    if customer_id:
        qs = qs.filter(payer_id=customer_id)
    return qs


def tariff_label(customer_id, fee_per_t, on: datetime.date) -> str:
    """Підпис тарифу рядка: примітка індивідуального тарифу, «пільговий», «загальний» чи «індивідуальний»."""
    if fee_per_t is None:
        return "комісія від фрахту (старий резерв)"
    if not fee_per_t:
        return "пільговий, 0 грн/т"
    tariff = tariffs.tariff_on(customer_id, on)
    if tariff and tariff.fee_per_t == fee_per_t:
        return tariff.note or "індивідуальний"
    return "загальний" if fee_per_t == tariffs.default_fee_per_t() else "індивідуальний"


def _line(invoice: Invoice) -> PlatformActLine:
    trip = invoice.trip
    order = trip.allocation.order
    payment = services.payment_of(trip)
    per_t = invoice.unit == "т"
    fee = invoice.price if per_t else None
    tonnes = invoice.quantity if per_t else (trip.unloaded_t or trip.planned_t or Decimal(0))
    on = timezone.localdate(payment.reserved_at) if payment else invoice.date
    return PlatformActLine(
        invoice=invoice, trip=trip, ttn_number=trip.ttn_number, trip_date=trip.date, delivered_on=invoice.date,
        route=f"{order.loading_point.name} — {order.unloading_point.name}"[:300], tonnes=tonnes, fee_per_t=fee,
        tariff=tariff_label(invoice.payer_id, fee, on)[:200], total=invoice.total, paid_by_reserve=payment is not None,
    )


# --- Закриття місяця ------------------------------------------------------------------------------------

def close_month(period: datetime.date, user=None, customer_id=None, today: datetime.date | None = None
                ) -> list[PlatformAct]:
    """Формує акти за місяць усім замовникам (або одному), у кого є рахунки за рейсами без акта.
    Ідемпотентно: замовник, якому акт за цей місяць уже сформовано, акта вдруге не отримає.
    Повертає щойно створені акти."""
    period = period.replace(day=1)
    last = month_end(period)
    if last >= (today or timezone.localdate()):
        raise ValidationError(f"Місяць {period_title(period)} ще не завершився — закрити можна з 1-го числа наступного.")
    ensure_trip_invoices(last, customer_id)
    customers = (pending_invoices(last, customer_id).exclude(payer__platform_acts__period=period)
                 .values_list("payer_id", flat=True).distinct())
    created = []
    for cid in sorted(set(customers)):
        act = _close_for(Company.objects.get(pk=cid), period, last, user)
        if act is not None:
            created.append(act)
    return created


def _close_for(customer: Company, period: datetime.date, last: datetime.date, user=None) -> PlatformAct | None:
    from notifications import events as notify  # сповіщення залежать від billing, не навпаки

    with transaction.atomic():
        # блокуємо замовника: паралельне закриття того самого місяця чекає й далі бачить готовий акт
        Company.objects.select_for_update().get(pk=customer.pk)
        if PlatformAct.objects.filter(customer=customer, period=period).exists():
            return None
        invoices = list(pending_invoices(last, customer.pk).select_for_update(of=("self",))
                        .select_related("trip__allocation__order__loading_point",
                                        "trip__allocation__order__unloading_point", "trip__payment")
                        .order_by("date", "id"))
        if not invoices:
            return None
        lines = [_line(i) for i in invoices]
        total = sum((ln.total for ln in lines), Decimal("0.00"))
        reserved = sum((ln.total for ln in lines if ln.paid_by_reserve), Decimal("0.00"))
        due = total - reserved
        vat_payer = platform_is_vat_payer()
        seq = next_number(StatementCounter.Kind.ACT, last.year)
        invoice_seq = next_number(StatementCounter.Kind.MONTH_INVOICE, last.year) if due > 0 else None
        act = PlatformAct.objects.create(
            customer=customer, period=period, year=last.year, seq=seq, number=f"А-{seq}/{last:%y}", date=last,
            total=total, vat=vat_of(total, vat_payer), vat_payer=vat_payer,
            tonnes=sum((ln.tonnes for ln in lines), Decimal(0)), reserved_total=reserved, due_total=due,
            invoice_seq=invoice_seq, invoice_number=f"М-{invoice_seq}/{last:%y}" if invoice_seq else "",
            issuer_details=_snapshot(platform_requisites()), payer_details=_snapshot(company_requisites(customer)),
            created_by=user,
        )
        for ln in lines:
            ln.act = act
        PlatformActLine.objects.bulk_create(lines)
        notify.platform_act_issued(act)
    return act


# --- Підпис, мовчання, зауваження -------------------------------------------------------------------------

def accept_days() -> int:
    return int(getattr(settings, "PLATFORM_ACT_ACCEPT_DAYS", 5))


def accept_deadline(act: PlatformAct):
    days = accept_days()
    if days <= 0 or act.state != PlatformAct.State.ISSUED:
        return None
    return act.created_at + datetime.timedelta(days=days)


def accept_overdue(now=None, customer_ids=None) -> int:
    """Акти без підпису й зауважень старші за PLATFORM_ACT_ACCEPT_DAYS днів — прийняті мовчанням."""
    days = accept_days()
    if days <= 0:
        return 0
    now = now or timezone.now()
    qs = PlatformAct.objects.filter(state=PlatformAct.State.ISSUED, created_at__lte=now - datetime.timedelta(days=days))
    if customer_ids is not None:
        qs = qs.filter(customer_id__in=customer_ids)
    return qs.update(state=PlatformAct.State.ACCEPTED, accepted_at=now)


@transaction.atomic
def sign(act: PlatformAct, user) -> PlatformAct:
    act = PlatformAct.objects.select_for_update().get(pk=act.pk)
    if act.state in (PlatformAct.State.SIGNED, PlatformAct.State.ACCEPTED):
        raise ValidationError("Акт уже підписано або прийнято.")
    act.state, act.signed_at, act.signed_by = PlatformAct.State.SIGNED, timezone.now(), user
    act.save(update_fields=["state", "signed_at", "signed_by"])
    return act


@transaction.atomic
def object_to(act: PlatformAct, user, text: str) -> PlatformAct:
    from notifications import events as notify

    text = " ".join(str(text or "").split())[:2000]
    if len(text) < 5:
        raise ValidationError("Опишіть зауваження: що саме не так в акті.")
    act = PlatformAct.objects.select_for_update().get(pk=act.pk)
    if act.state != PlatformAct.State.ISSUED:
        raise ValidationError("Зауваження можна заявити лише до підпису чи прийняття акта.")
    act.state, act.objection, act.objected_at = PlatformAct.State.OBJECTED, text, timezone.now()
    act.save(update_fields=["state", "objection", "objected_at"])
    notify.platform_act_objected(act, user)
    return act


def mark_invoice_paid(act: PlatformAct, when=None) -> bool:
    """Оператор позначає рахунок за місяць оплаченим (до підключення банку)."""
    if not act.invoice_number or act.invoice_paid_at:
        return False
    PlatformAct.objects.filter(pk=act.pk).update(invoice_paid_at=when or timezone.now())
    return True


def in_month_invoice(trip: Trip) -> bool:
    """Плата платформи за рейс уже в рахунку за місяць (не через резерв) — резервувати не можна."""
    return PlatformActLine.objects.filter(trip=trip, paid_by_reserve=False).exists()


# --- Для кабінету ---------------------------------------------------------------------------------------

def _requisites(act: PlatformAct) -> tuple[dict, dict]:
    issuer = _from_snapshot(act.issuer_details or {}, PLATFORM_REQUIRED)
    if not issuer["configured"]:  # як у рахунках: поки реквізити платформи не налаштовано — поточні
        issuer = platform_requisites()
    return issuer, _from_snapshot(act.payer_details or {}, ())


def brief(act: PlatformAct) -> dict:
    return {
        "id": act.id, "number": act.number, "date": act.date, "period": act.period,
        "period_title": period_title(act.period), "customer": str(act.customer),
        "total": act.total, "vat": act.vat, "vat_payer": act.vat_payer, "tonnes": act.tonnes,
        "trips_count": act.lines_count if hasattr(act, "lines_count") else act.lines.count(),
        "reserved_total": act.reserved_total, "due_total": act.due_total,
        "invoice_number": act.invoice_number, "invoice_paid_at": act.invoice_paid_at,
        "state": act.state, "state_display": act.get_state_display(),
        "signed_at": act.signed_at, "accepted_at": act.accepted_at, "accept_deadline": accept_deadline(act),
        "objection": act.objection,
    }


def document(act: PlatformAct) -> dict:
    """Усе для друкованих форм акта й рахунку за місяць."""
    issuer, payer = _requisites(act)
    lines = list(act.lines.select_related("trip").order_by("delivered_on", "id"))
    rows = [{
        "trip_id": ln.trip_id, "ttn_number": ln.ttn_number, "trip_date": ln.trip_date,
        "delivered_on": ln.delivered_on, "route": ln.route, "tonnes": ln.tonnes, "fee_per_t": ln.fee_per_t,
        "tariff": ln.tariff, "total": ln.total, "paid_by_reserve": ln.paid_by_reserve,
        "earlier_period": ln.delivered_on < act.period, "invoice_id": ln.invoice_id,
    } for ln in lines]
    due_rows = [r for r in rows if not r["paid_by_reserve"]]
    due_vat = vat_of(act.due_total, act.vat_payer)
    last = act.date
    return {
        **brief(act),
        "trips_count": len(rows),
        "period_to": last,
        "period_text": f"з 01 по {last.day:02d} {MONTHS_GEN[last.month - 1]} {last.year} року",
        "issuer": issuer, "payer": payer, "lines": rows, "due_lines": due_rows,
        "total_in_words": amount_in_words(act.total),
        "vat_in_words": amount_in_words(act.vat) if act.vat_payer else "",
        "due_vat": due_vat,
        "due_in_words": amount_in_words(act.due_total),
        "due_vat_in_words": amount_in_words(due_vat) if act.vat_payer else "",
        "free_tonnes": sum((ln.tonnes for ln in lines if ln.fee_per_t == 0), Decimal(0)),
        "signed_by": act.signed_by.get_full_name() or act.signed_by.email if act.signed_by_id else "",
        "objected_at": act.objected_at,
        "created_at": act.created_at,
    }


def acts_for(company_ids, q: Q | None = None):
    qs = PlatformAct.objects.filter(customer_id__in=company_ids).select_related("customer")
    return qs.filter(q) if q is not None else qs
