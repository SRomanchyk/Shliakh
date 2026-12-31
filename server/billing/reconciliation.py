"""Акт звірки взаєморозрахунків за період: з контрагентом (фрахт) і з платформою (послуги платформи).

Сторона звірки — компанія користувача («ми»). Записи з її боку:
- дебет — нам винні більше: ми виставили рахунок (перевізник → замовнику) або ми сплатили (замовник);
- кредит — ми винні більше: нам виставили рахунок або нам сплатили.
Сальдо = дебет − кредит: «+» — контрагент винен нам, «−» — ми винні контрагенту.
Дані другої сторони — ті самі записи дзеркально (дебет ↔ кредит): обидві сторони працюють з даними платформи,
тож розбіжностей між ними не буває; колонку другої сторони показуємо, бо так виглядає акт звірки.

Звідки записи (з контрагентом):
1. Рахунки на фрахт між нами — за датою рахунку, повною сумою (фрахт, простій, доплати за зміну маршруту):
   рахунки й акти на фрахт з вибраних ТТН (FreightBill, з 31.12.2026; анульовані — ні) і старі рахунки на фрахт
   за рейс (Invoice kind=freight).
2. Оплати: фрахт, виплачений перевізнику з резерву після приймання (дата виплати — як у «Фінансах»),
   разом із зарезервованою доплатою за зміну маршруту, мінус утримане за актами компенсацій. Простій понад
   норму сплачується поза резервом — платформа цієї оплати не бачить, тому він лишається в сальдо, доки
   оплату не внесуть (точка розширення нижче).
3. Гроші в резерві, ще не виплачені, сальдо не змінюють і показуються окремо (довідково).
4. EXTRA_SOURCES — точка розширення: коригувальні документи до рахунків (billing/corrections, інший агент),
   оплати поза платформою тощо. Функція (company, counterparty) → ітерабельне Entry з боку company.

З платформою: нараховує рахунок на послуги платформи за рейсом (місячний акт лише зводить їх — див.
billing/statements.py, подвійного нарахування немає); оплати — плата платформи з резерву на дату виплати
й рахунок за місяць, позначений оплаченим.
"""

import datetime
from dataclasses import asdict, dataclass
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from trips import compensation
from trips.models import Trip

from . import services
from .invoices import platform_requisites
from .models import FreightBill, Invoice, PlatformAct

ZERO = Decimal("0.00")


@dataclass
class Entry:
    date: datetime.date
    document: str      # «Рахунок № 12/27 (ТТН …)», «Оплата за ТТН …»
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    kind: str = ""     # invoice | payment | correction | …
    trip_id: int | None = None


# Точка розширення: (company, counterparty | None для платформи) → Entry з боку company
EXTRA_SOURCES: list = []
EXTRA_PLATFORM_SOURCES: list = []


def _day(value) -> datetime.date:
    return timezone.localdate(value) if isinstance(value, datetime.datetime) else value


def _pair_trips(company_id: int, other_id: int):
    """Рейси, де одна з компаній — замовник, а друга — перевізник (свій транспорт — ні)."""
    return (Trip.objects.filter(allocation__own_fleet=False)
            .filter(Q(allocation__order__customer_id=company_id, allocation__carrier_id=other_id)
                    | Q(allocation__order__customer_id=other_id, allocation__carrier_id=company_id))
            .select_related("allocation__order", "payment")
            .prefetch_related("compensations", "change_requests", "queue_visits"))


def _paid_freight(trip: Trip) -> Decimal:
    """Скільки перевізник отримав з резерву: фрахт (з урахуванням утримань за компенсаціями) + доплата
    за зміну маршруту, що була в резерві."""
    a = services.amounts(trip)
    info = compensation.finance_info(trip)
    freight = info["payout"] if info else a["freight"]
    payment = services.payment_of(trip)
    redirect = min(payment.redirect_reserved, a["redirect"]) if payment else ZERO
    return services.money(freight + redirect)


def counterparty_entries(company, other) -> tuple[list[Entry], list[dict]]:
    """Усі записи звірки company з other (без меж періоду) і довідка «у резерві, ще не виплачено»."""
    entries: list[Entry] = []
    for inv in Invoice.objects.filter(kind=Invoice.Kind.FREIGHT).filter(
            Q(issuer=company, payer=other) | Q(issuer=other, payer=company)).select_related("trip"):
        doc = f"Рахунок на фрахт № {inv.number} (ТТН {inv.trip.ttn_number})"
        mine = inv.issuer_id == company.pk
        entries.append(Entry(inv.date, doc, inv.total if mine else ZERO, ZERO if mine else inv.total,
                             "invoice", inv.trip_id))
    bills = (FreightBill.objects.exclude(state=FreightBill.State.CANCELLED)
             .filter(Q(carrier=company, customer=other) | Q(carrier=other, customer=company)))
    for bill in bills:
        count = bill.lines.count()
        doc = f"Рахунок на фрахт № {bill.invoice_number}, акт № {bill.act_number} ({count} ТТН)"
        mine = bill.carrier_id == company.pk
        entries.append(Entry(bill.date, doc, bill.total if mine else ZERO, ZERO if mine else bill.total, "invoice"))
    reserved = []
    for trip in _pair_trips(company.pk, other.pk):
        code, paid_at = services.status(trip)
        we_pay = trip.allocation.order.customer_id == company.pk
        if code == services.PAID and paid_at:
            amount = _paid_freight(trip)
            if amount:
                doc = f"Оплата фрахту з резерву за ТТН {trip.ttn_number}"
                entries.append(Entry(_day(paid_at), doc, amount if we_pay else ZERO, ZERO if we_pay else amount,
                                     "payment", trip.id))
        elif code in (services.RESERVED, services.DISPUTE):
            payment = services.payment_of(trip)
            reserved.append({"date": _day(payment.reserved_at), "ttn_number": trip.ttn_number, "trip_id": trip.id,
                             "amount": services.amounts(trip)["freight"] + payment.redirect_reserved,
                             "frozen": services.frozen(trip)})
    for source in EXTRA_SOURCES:
        entries.extend(source(company, other))
    return entries, reserved


def platform_entries(company) -> tuple[list[Entry], list[dict]]:
    """Звірка компанії-замовника з платформою: рахунки на послуги платформи й оплати."""
    entries: list[Entry] = []
    reserved = []
    invoices = (Invoice.objects.filter(kind=Invoice.Kind.COMMISSION, payer=company)
                .select_related("trip__allocation__order", "trip__payment", "platform_act_line"))
    for inv in invoices:
        trip = inv.trip
        entries.append(Entry(inv.date, f"Рахунок на послуги платформи № {inv.number} (ТТН {trip.ttn_number})",
                             ZERO, inv.total, "invoice", trip.id))
        payment = services.payment_of(trip)
        if payment is None or not inv.total:
            continue
        code, paid_at = services.status(trip)
        if code == services.PAID and paid_at:
            entries.append(Entry(_day(paid_at), f"Плата платформи з резерву за ТТН {trip.ttn_number}",
                                 inv.total, ZERO, "payment", trip.id))
        elif code in (services.RESERVED, services.DISPUTE):
            reserved.append({"date": _day(payment.reserved_at), "ttn_number": trip.ttn_number, "trip_id": trip.id,
                             "amount": inv.total, "frozen": ZERO})
    for act in PlatformAct.objects.filter(customer=company, invoice_paid_at__isnull=False):
        entries.append(Entry(_day(act.invoice_paid_at), f"Оплата рахунку за місяць № {act.invoice_number}",
                             act.due_total, ZERO, "payment"))
    for source in EXTRA_PLATFORM_SOURCES:
        entries.extend(source(company, None))
    return entries, reserved


def _saldo(entries) -> Decimal:
    return sum((e.debit - e.credit for e in entries), ZERO)


def statement(company, other, date_from: datetime.date, date_to: datetime.date) -> dict:
    """Акт звірки за період. other=None — звірка з платформою."""
    if other is None:
        entries, reserved = platform_entries(company)
        other_party = {**platform_requisites(), "name": platform_requisites()["name"] or "Платформа «Шлях»"}
    else:
        entries, reserved = counterparty_entries(company, other)
        other_party = _party(other)
    entries.sort(key=lambda e: (e.date, e.kind != "invoice", e.document))
    before = [e for e in entries if e.date < date_from]
    within = [e for e in entries if date_from <= e.date <= date_to]
    opening = _saldo(before)
    debit = sum((e.debit for e in within), ZERO)
    credit = sum((e.credit for e in within), ZERO)
    closing = opening + debit - credit
    rows = [asdict(e) for e in within]
    return {
        "company": _party(company), "counterparty": other_party, "with_platform": other is None,
        "date_from": date_from, "date_to": date_to,
        "opening": opening, "debit": debit, "credit": credit, "closing": closing,
        "rows": rows,
        # дзеркально — дані другої сторони
        "mirror": {"opening": -opening, "debit": credit, "credit": debit, "closing": -closing},
        "reserved": [r for r in reserved if r["date"] <= date_to],
        "closing_text": _closing_text(closing, company, other_party),
    }


def _party(company) -> dict:
    return {"name": str(company), "code": company.code, "address": company.legal_address}


def _closing_text(closing: Decimal, company, other_party: dict) -> str:
    if not closing:
        return "Заборгованості між сторонами немає."
    amount = f"{abs(closing):,.2f}".replace(",", " ").replace(".", ",")
    if closing > 0:
        return f"Заборгованість {other_party['name']} перед {company}: {amount} грн."
    return f"Заборгованість {company} перед {other_party['name']}: {amount} грн."


# --- коригування до рахунків у звірці (зведення хвилі 6: billing/corrections) ------------------------
# Коригування — продовження рахунку: з боку виставника різниця в плюс — дебет, у мінус — кредит (і навпаки
# для платника). Оплати з резерву вже рахуються за поточними вагами, тож сальдо після коригування сходиться.

def _correction_entry(cor, mine: bool) -> Entry:
    doc = f"Коригування № {cor.number} до рахунку № {cor.doc_number} (ТТН {cor.trip.ttn_number})"
    diff = cor.difference
    up = (diff >= 0) == mine  # дебет з боку company
    amount = abs(diff)
    return Entry(cor.date, doc, amount if up else ZERO, ZERO if up else amount, "correction", cor.trip_id)


def _freight_corrections(company, other):
    from .models import InvoiceCorrection

    qs = (InvoiceCorrection.objects
          .filter(Q(invoice__kind=Invoice.Kind.FREIGHT) | Q(freight_bill__isnull=False))
          .exclude(freight_bill__state=FreightBill.State.CANCELLED)  # анульований документ — без коригувань
          .filter(Q(issuer=company, payer=other) | Q(issuer=other, payer=company))
          .select_related("invoice", "freight_bill", "trip"))
    return [_correction_entry(c, c.issuer_id == company.pk) for c in qs]


def _platform_corrections(company, _other):
    from .models import InvoiceCorrection

    qs = (InvoiceCorrection.objects.filter(invoice__kind=Invoice.Kind.COMMISSION, payer=company)
          .select_related("invoice", "trip"))
    return [_correction_entry(c, False) for c in qs]


EXTRA_SOURCES.append(_freight_corrections)
EXTRA_PLATFORM_SOURCES.append(_platform_corrections)
