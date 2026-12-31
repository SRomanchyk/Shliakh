"""Коригування до рахунку (хвиля 6: гроші й документи; коротко — docs/invoice-corrections.md).

Виставлений рахунок не переписується (номер, дата, суми й реквізити зафіксовані при виставленні). Якщо після
виставлення змінюється сума, формується **коригувальний документ** «Коригування № К-…/рр до рахунку № … від …»:
рядки «було» й «стало», різниця (плюс — замовник доплачує, мінус — повертається замовнику), ПДВ, виділений з
різниці (20/120, якщо виставник рахунку — платник ПДВ), причина й посилання на підставу. Номер — у власній
серії виставника на рік (CorrectionCounter, select_for_update — без гонок і пропусків), реквізити — знімок на
момент коригування.

**Коли коригування, а коли компенсація (правило):**
- Змінилась **ціна послуги** — коригування рахунку:
  * виправлення ваги за талоном після доставки (TripWeightCorrection, вносить оператор): фрахт за тонну
    (за вагою, обраною в замовленні — ПС-14) і плата платформи (за вагою на вивантаженні);
  * підписаний сторонами (чи прийнятий мовчанням після рішення оператора) акт **коригування простою**
    за спором — Compensation виду IDLE. Сам акт — погодження сторін (підстава), а коригування — документ до
    рахунку з номером і ПДВ; у «Фінансах» сума показується один раз: до підпису — як «коригування простою»
    компенсації, після — як коригування рахунку;
  * доплата за зміну маршруту, погоджена вже після виставлення рахунку (зазвичай маршрут змінюється до
    доставки й доплата входить у сам рахунок).
- **Відшкодування збитків** (недостача, пошкодження) — НЕ коригування: акт врегулювання (Compensation виду
  SHORTAGE/DAMAGE) уже є окремим документом із заліком (утримання з фрахту) чи окремою вимогою. Ціна
  перевезення від цього не змінюється: фрахт за тонну вже рахується за меншою з двох ваг (ПС-14). Якщо ж за
  спором з'ясувалось, що помилкова сама вага в талоні, оператор вносить виправлення ваги — і тоді коригування.
- Свій транспорт — рахунків немає, коригувань теж.

**До якого документа (з 31.12.2026):** рахунки на фрахт за рейс більше не формуються — перевізник формує
рахунок і акт на фрахт з вибраних ТТН (billing/freight_bills.py). Коригування фрахту — до цього документа,
рядок за ТТН (InvoiceCorrection.freight_bill + trip); «було» — рядок ТТН у документі з попередніми коригуваннями
цієї ТТН. Старі рахунки на фрахт за рейс (Invoice kind=freight) підтримуються як і раніше. ТТН, ще не включена
в рахунок і акт, коригування не потребує: документ візьме поточні суми. Анульований документ не коригується.

Як рахується «стало»: від рахунку, а не від поточних налаштувань — ставка фрахту й плати платформи беруться з
рахунку (ціна рядка), кількість — з поточних ваг рейсу; простій понад норму — як у рахунку; доплати за зміну
маршруту — поточні; плюс рядки «коригування простою за актом №…» за підписаними актами. «Було» — рядки рахунку
з усіма попередніми коригуваннями (останнє «стало»). Якщо суми однакові — коригування не формується.

Гроші: реального руху немає, доки не підключено банк; різниця лише показується у «Фінансах» і в картці рейсу
(до повернення / до доплати).
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from audit.services import log
from trips.compensation import freight_weight
from trips.models import Trip

from . import invoices, services
from .models import CorrectionCounter, FreightBillLine, Invoice, InvoiceCorrection, TripWeightCorrection

R = InvoiceCorrection.Reason
ZERO = Decimal("0.00")


# --- Рядки «було» / «стало» ----------------------------------------------------------------------

def _line(key: str, description: str, quantity, unit: str, price, total) -> dict:
    return {"key": key, "description": description, "quantity": str(quantity), "unit": unit,
            "price": str(price), "total": str(services.money(Decimal(total)))}


def _total(lines: list[dict]) -> Decimal:
    return sum((Decimal(line["total"]) for line in lines), ZERO)


def invoice_lines(invoice) -> list[dict]:
    """Рядки рахунку з ключами (main, idle_loading, idle_unloading, redirect:<опис>, idle_act:<id>) — як у документі.
    invoice — старий рахунок за рейсом (Invoice) або рядок ТТН рахунку й акта на фрахт (FreightBillLine)."""
    if isinstance(invoice, FreightBillLine):
        first = invoice.freight
    else:
        first = invoice.total - invoice.idle_sum - (invoice.redirect_total or ZERO)
    result = [_line("main", invoice.description, invoice.quantity, invoice.unit, invoice.price, first)]
    for key, prefix, _ in invoices.IDLE_POINTS:
        if getattr(invoice, f"{prefix}total"):
            result.append(_line(f"idle_{key}", getattr(invoice, f"{prefix}description"),
                                getattr(invoice, f"{prefix}hours"), "год", getattr(invoice, f"{prefix}price"),
                                getattr(invoice, f"{prefix}total")))
    for line in invoice.redirect_lines or []:
        result.append(_line(f"redirect:{line['description']}", line["description"], line["quantity"], line["unit"],
                            line["price"], line["total"]))
    result += [dict(line) for line in getattr(invoice, "adjust_lines", None) or []]  # акти простою до формування
    return result


def _corrections_of(doc):
    """Коригування документа: старого рахунку — усі; рядка рахунку й акта — лише цієї ТТН."""
    if isinstance(doc, FreightBillLine):
        return InvoiceCorrection.objects.filter(freight_bill_id=doc.bill_id, trip_id=doc.trip_id)
    return doc.corrections.all()


def current_lines(invoice) -> list[dict]:
    """«Було» для наступного коригування: рахунок (рядок ТТН) з усіма попередніми коригуваннями."""
    last = _corrections_of(invoice).order_by("-created_at", "-id").first()
    return list(last.after_lines) if last else invoice_lines(invoice)


def effective_total(invoice) -> Decimal:
    last = _corrections_of(invoice).order_by("-created_at", "-id").first()
    return last.after_total if last else invoice.total


def signed_idle_acts(trip: Trip) -> list:
    """Підписані (чи прийняті мовчанням) акти коригування простою за рейсом."""
    from trips.models import Compensation as C

    return sorted((c for c in trip.compensations.all() if c.kind == C.Kind.IDLE and c.state == C.State.SIGNED),
                  key=lambda c: (c.settlement_at or c.created_at, c.pk))


def _act_line(comp) -> dict:
    from trips.models import Compensation as C

    sign = Decimal(1) if comp.payer == C.Payer.CUSTOMER else Decimal(-1)
    amount = services.money(sign * (comp.amount or ZERO))
    when = f" від {timezone.localdate(comp.settlement_at):%d.%m.%Y}" if comp.settlement_at else ""
    what = "збільшення" if amount > 0 else "зменшення"
    return _line(f"idle_act:{comp.pk}", f"Коригування простою ({what}) за актом № {comp.number}{when}",
                 Decimal(1), "посл.", amount, amount)


def expected_lines(invoice, trip: Trip) -> list[dict]:
    """«Стало»: рядки рахунку за поточними даними рейсу (див. опис модуля)."""
    base = invoice_lines(invoice)
    main = base[0]
    if invoice.kind == Invoice.Kind.FREIGHT:
        if invoice.unit == "т":
            qty = freight_weight(trip) or trip.unloaded_t or Decimal(0)
            main = _line("main", invoice.description, qty, "т", invoice.price, invoice.price * qty)
        result = [main] + [line for line in base if line["key"] in ("idle_loading", "idle_unloading")]
        redirect = [_line(f"redirect:{line['description']}", line["description"], line["quantity"], line["unit"],
                          line["price"], line["total"]) for line in services.redirect_lines(trip)]
        result += redirect
        result += [_act_line(c) for c in signed_idle_acts(trip)]
        return result
    # послуги платформи: тонни на вивантаженні × ставка з рахунку; старі резерви — % від фрахту
    if invoice.unit == "т":
        qty = trip.unloaded_t or Decimal(0)
        main = _line("main", invoice.description, qty, "т", invoice.price, invoice.price * qty)
    else:
        payment = services.payment_of(trip)
        percent = payment.commission_percent if payment and payment.commission_percent is not None else None
        if percent is not None:
            fee = services.money(services.amounts(trip)["freight"] * percent / 100)
            main = _line("main", invoice.description, Decimal(1), invoice.unit, fee, fee)
    return [main]


def compare(before: list[dict], after: list[dict]) -> list[dict]:
    """Рядки для документа: було / стало / різниця за ключем рядка (порядок — як у «було», нові — в кінці)."""
    b = {line["key"]: line for line in before}
    a = {line["key"]: line for line in after}
    keys = [line["key"] for line in before] + [line["key"] for line in after if line["key"] not in b]
    rows = []
    for key in keys:
        old, new = b.get(key), a.get(key)
        ref = new or old
        old_total = Decimal(old["total"]) if old else ZERO
        new_total = Decimal(new["total"]) if new else ZERO
        rows.append({
            "description": ref["description"], "unit": ref["unit"],
            "before": {"quantity": Decimal(old["quantity"]), "price": Decimal(old["price"]), "total": old_total}
            if old else None,
            "after": {"quantity": Decimal(new["quantity"]), "price": Decimal(new["price"]), "total": new_total}
            if new else None,
            "difference": new_total - old_total,
        })
    return rows


# --- Нумерація -----------------------------------------------------------------------------------

def series_of(issuer_id) -> str:
    return f"c{issuer_id}" if issuer_id else "platform"


def next_number(issuer_id, year: int) -> tuple[str, int, str]:
    """Наступний номер коригування виставника на рік: (серія, № за рік, «К-№/рр»). Викликати в транзакції,
    що зберігає коригування: рядок лічильника заблоковано до її кінця."""
    series = series_of(issuer_id)
    with transaction.atomic():
        CorrectionCounter.objects.get_or_create(series=series, year=year)
        counter = CorrectionCounter.objects.select_for_update().get(series=series, year=year)
        counter.last += 1
        counter.save(update_fields=["last"])
    return series, counter.last, f"К-{counter.last}/{year % 100:02d}"


# --- Формування ----------------------------------------------------------------------------------

def _vat(difference: Decimal, vat_payer: bool) -> Decimal:
    """ПДВ, що міститься в різниці (зі знаком різниці)."""
    vat = invoices.vat_of(abs(difference), vat_payer)
    return -vat if difference < 0 else vat


@transaction.atomic
def sync(trip: Trip, reason: str, basis: str, user=None, dispute=None, compensation=None,
         weight_correction=None) -> list[InvoiceCorrection]:
    """Звіряє виставлені рахунки рейсу з поточними даними й на кожну різницю формує коригування.
    Повторний виклик без змін нічого не створює. Повертає щойно створені коригування."""
    trip = Trip.objects.select_related("allocation__order__customer", "allocation__carrier").get(pk=trip.pk)
    if trip.allocation.own_fleet:
        return []  # свій транспорт: рахунків немає
    created = []
    # старі рахунки за рейс (фрахт і послуги платформи) і чинний рядок рахунку й акта на фрахт
    docs = list(Invoice.objects.select_for_update().filter(trip=trip).order_by("kind"))
    docs += list(FreightBillLine.objects.select_for_update(of=("self",)).filter(trip=trip, active=True)
                 .select_related("bill__carrier", "bill__customer"))
    for invoice in docs:
        before = current_lines(invoice)
        after = expected_lines(invoice, trip)
        before_total, after_total = _total(before), _total(after)
        difference = after_total - before_total
        if not difference:
            continue
        date = timezone.localdate()
        if isinstance(invoice, FreightBillLine):
            bill = invoice.bill
            doc = {"freight_bill": bill, "issuer": bill.carrier, "payer": bill.customer}
            vat_payer = bill.vat_payer
        else:
            doc = {"invoice": invoice, "issuer": invoice.issuer, "payer": invoice.payer}
            vat_payer = invoice.vat_payer
        series, seq, number = next_number(doc["issuer"].pk if doc["issuer"] else None, date.year)
        snapshot = invoices.snapshot_requisites(doc["issuer"], doc["payer"])
        corr = InvoiceCorrection.objects.create(
            **doc, trip=trip, series=series, year=date.year,
            seq=seq, number=number, date=date, reason=reason, basis=basis[:300], dispute=dispute,
            compensation=compensation, weight_correction=weight_correction, before_lines=before, after_lines=after,
            before_total=before_total, after_total=after_total, difference=difference,
            vat=_vat(difference, vat_payer), vat_payer=vat_payer, created_by=_user(user), **snapshot,
        )
        created.append(corr)
        _after_create(corr, user)
    return created


def _user(user):
    return user if getattr(user, "is_authenticated", False) else None


def _after_create(corr: InvoiceCorrection, user=None) -> None:
    from notifications import events as notify
    from trips.models import TripEvent

    trip = corr.trip
    word = "доплата" if corr.difference > 0 else "повернення"
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=timezone.now(), created_by=_user(user),
                             note=(f"Коригування № {corr.number} до рахунку № {corr.doc_number} "
                                   f"({corr.doc_kind_display.lower()}): {corr.get_reason_display().lower()}, "
                                   f"{word}")[:300])
    log(user, "invoice_correction", corr,
        f"Коригування № {corr.number} до рахунку № {corr.doc_number}: було {corr.before_total}, "
        f"стало {corr.after_total}, різниця {corr.difference} грн. Підстава: {corr.basis}"[:500],
        company=corr.payer)
    notify.invoice_correction(corr, actor=user)


def after_idle_act_signed(comp, user=None) -> list[InvoiceCorrection]:
    """Акт коригування простою підписано (чи прийнято мовчанням) — коригування рахунку на фрахт, якщо він уже є
    (якщо рахунку ще немає, коригування сформується одразу після його виставлення — after_issue)."""
    when = f" від {timezone.localdate(comp.settlement_at):%d.%m.%Y}" if comp.settlement_at else ""
    return sync(comp.trip, R.IDLE, f"Акт коригування простою № {comp.number}{when} за спором "
                                   f"«{comp.dispute.get_reason_display().lower()}»",
                user=user, dispute=comp.dispute, compensation=comp)


def after_issue(trip: Trip) -> list[InvoiceCorrection]:
    """Рахунки щойно виставлено: акти коригування простою, підписані ще до рахунку, — окремими коригуваннями."""
    created = []
    for comp in signed_idle_acts(trip):
        if not InvoiceCorrection.objects.filter(trip=trip, compensation=comp).exists():
            created += after_idle_act_signed(comp)
    return created


def after_route_change(req, user=None) -> list[InvoiceCorrection]:
    """Зміну маршруту з доплатою виконано, коли рахунок уже виставлено — коригування рахунку на фрахт."""
    if not (Invoice.objects.filter(trip_id=req.trip_id).exists()
            or FreightBillLine.objects.filter(trip_id=req.trip_id, active=True).exists()):
        return []
    doc = f"додаткова угода № {req.addendum_number}" if getattr(req, "addendum_number", "") else "погоджений запит"
    return sync(req.trip, R.REDIRECT, f"{req.get_kind_display()}: {doc}", user=user)


@transaction.atomic
def correct_weight(trip: Trip, *, loaded_t=None, unloaded_t=None, ticket: str, reason: str, user=None,
                   dispute=None) -> TripWeightCorrection:
    """Оператор виправляє вагу доставленого рейсу за талоном: нова вага в рейсі, запис «було → стало», журнал
    і коригування виставлених рахунків (фрахт і плата платформи)."""
    from django.core.exceptions import ValidationError

    from trips.models import TripEvent

    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if trip.status != Trip.Status.DELIVERED:
        raise ValidationError("Вагу виправляють лише в доставленому рейсі; до доставки її вносять кроками рейсу.")
    if loaded_t is None and unloaded_t is None:
        raise ValidationError("Вкажіть нову вагу на завантаженні чи на вивантаженні.")
    if not (ticket or "").strip() or not (reason or "").strip():
        raise ValidationError("Вкажіть № талона зважування й підставу виправлення.")
    fix = TripWeightCorrection.objects.create(
        trip=trip, old_loaded_t=trip.loaded_t, old_unloaded_t=trip.unloaded_t, loaded_t=loaded_t,
        unloaded_t=unloaded_t, ticket=ticket.strip(), reason=reason.strip(), dispute=dispute, created_by=_user(user),
    )
    fields, parts = [], []
    if loaded_t is not None and loaded_t != trip.loaded_t:
        parts.append(f"завантаження {trip.loaded_t} → {loaded_t} т")
        trip.loaded_t = loaded_t
        fields.append("loaded_t")
    if unloaded_t is not None and unloaded_t != trip.unloaded_t:
        parts.append(f"вивантаження {trip.unloaded_t} → {unloaded_t} т")
        trip.unloaded_t, trip.unloading_ticket = unloaded_t, ticket.strip()
        fields += ["unloaded_t", "unloading_ticket"]
    if fields:
        trip.save(update_fields=fields)
    text = f"Виправлено вагу за талоном № {fix.ticket}: {', '.join(parts) or 'без змін'}. Підстава: {fix.reason}"
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=timezone.now(), created_by=_user(user),
                             note=text[:300])
    log(user, "trip_weight_corrected", trip, text[:500], company=trip.allocation.order.customer)
    sync(trip, R.WEIGHT, f"Виправлення ваги за талоном № {fix.ticket} від {timezone.localdate():%d.%m.%Y}: "
                         f"{fix.reason}", user=user, dispute=dispute, weight_correction=fix)
    return fix


# --- Показ -----------------------------------------------------------------------------------------

def visible(trip: Trip, company_ids: set[int]) -> list[InvoiceCorrection]:
    """Коригування, які бачить компанія: ті самі правила, що й для рахунків (виставник і платник)."""
    kinds = invoices.visible_kinds(trip, company_ids)
    if not kinds:
        return []
    return [c for c in trip.invoice_corrections.select_related("invoice", "freight_bill").order_by("created_at", "id")
            if c.doc_kind in kinds]


def brief(corr: InvoiceCorrection) -> dict:
    return {"id": corr.id, "number": corr.number, "date": corr.date, "kind": corr.doc_kind,
            "invoice_id": corr.invoice_id, "invoice_number": corr.doc_number, "invoice_date": corr.doc_date,
            "freight_bill_id": corr.freight_bill_id, "trip_id": corr.trip_id, "ttn_number": corr.trip.ttn_number,
            "reason": corr.reason, "reason_display": corr.get_reason_display(), "basis": corr.basis,
            "before_total": corr.before_total, "after_total": corr.after_total, "difference": corr.difference,
            "vat": corr.vat, "vat_payer": corr.vat_payer}


def _requisites(details: dict) -> dict:
    data = {f: details.get(f, "") for f in invoices.SNAPSHOT_FIELDS}
    data["vat_payer"] = bool(details.get("vat_payer"))
    data["configured"] = bool(data["iban"] and data["bank"])
    return data


def document(corr: InvoiceCorrection) -> dict:
    """Усе для друкованої форми коригування."""
    from .words import amount_in_words

    trip = corr.trip
    if corr.freight_bill_id:  # «сума рахунку» — рядок цієї ТТН у рахунку й акті
        line = FreightBillLine.objects.filter(bill_id=corr.freight_bill_id, trip_id=trip.pk).first()
        invoice_total = line.total if line else corr.freight_bill.total
    else:
        invoice_total = corr.invoice.total
    return {
        **brief(corr),
        "kind_display": corr.doc_kind_display,
        "act_number": corr.freight_bill.act_number if corr.freight_bill_id else "",
        "issuer": _requisites(corr.issuer_details or {}),
        "issuer_is_platform": corr.issuer_id is None,
        "payer": _requisites(corr.payer_details or {}),
        "trip": {"id": trip.id, "ttn_number": trip.ttn_number, "order_id": trip.allocation.order_id,
                 "order_number": trip.allocation.order.number},
        "contract_number": trip.allocation.contract_number,
        "invoice_total": invoice_total,
        "rows": compare(corr.before_lines, corr.after_lines),
        "dispute_id": corr.dispute_id,
        "compensation": ({"id": corr.compensation_id, "number": corr.compensation.number}
                         if corr.compensation_id else None),
        "difference_in_words": amount_in_words(abs(corr.difference)),
        "vat_in_words": amount_in_words(abs(corr.vat)) if corr.vat_payer else "",
        "created_at": corr.created_at,
    }


def finance_info(trip: Trip, as_customer: bool) -> dict | None:
    """Коригування рейсу для «Фінансів» і картки рейсу: різниця за рахунком на фрахт і (замовнику) за рахунком
    на послуги платформи. Плюс — замовник доплачує, мінус — повертається замовнику. None — коригувань немає.
    Бере prefetch trip.invoice_corrections (з invoice), якщо є. Коригування анульованого рахунку й акта не рахуються."""
    items = [c for c in trip.invoice_corrections.all()
             if not (c.freight_bill_id and c.freight_bill.state == c.freight_bill.State.CANCELLED)]
    if not items:
        return None
    freight = sum((c.difference for c in items if c.doc_kind == Invoice.Kind.FREIGHT), ZERO)
    commission = sum((c.difference for c in items if c.doc_kind == Invoice.Kind.COMMISSION), ZERO)
    if not as_customer:  # перевізнику плата платформи ні до чого
        items = [c for c in items if c.doc_kind == Invoice.Kind.FREIGHT]
        if not items:
            return None
        commission = ZERO
    total = freight + commission
    return {"freight": freight, "commission": commission if as_customer else None, "total": total,
            "refund": -total if total < 0 else ZERO, "topup": total if total > 0 else ZERO, "count": len(items),
            "numbers": [c.number for c in sorted(items, key=lambda c: (c.created_at, c.pk))]}
