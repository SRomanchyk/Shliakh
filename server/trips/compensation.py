"""Компенсації недовозів і пошкоджень, коригування простою (задача 2.7, docs/exception-processes.md розділ 4).

Звідки береться компенсація:
1. Спір про недостачу чи пошкодження відкрито на вимогу замовника (або відправника чи одержувача) —
   друга сторона договору перевізник. Замовник формує **претензію** (form_claim): розрахунок за формулою
   4.2 із даних рейсу. Якщо спір відкрив сам замовник, претензія формується одразу (ensure_claim).
   Відповідь перевізника — відповідь у спорі (trips.services.respond_dispute).
2. Спір закрито з сумою (сторони погодили — SETTLED; або прийнято рішення оператора — RESOLVED) →
   **акт врегулювання** (on_dispute_closed): сума не більша за вартість втраченого вантажу (4.3),
   утримання з фрахту — не більше фрахту рейсу, решта — окремою вимогою. Вимогу відхилено чи рішення
   не прийнято — претензія закривається без компенсації.
3. Акт підписують замовник і перевізник (sign_settlement; підпис — integrations.signature, поки імітація;
   згодом Вчасно ЕДО). Після рішення оператора мовчання 5 днів = прийнято (accept_overdue_settlements).
4. Спір про простій, закритий із сумою, — **коригування простою до рахунку на фрахт**: рахунок не
   змінюється, коригування — окремим документом (4.5).

Гроші: утримання з фрахту й повернення замовнику — лише показ у «Фінансах» (finance_info); реального руху
немає, доки не підключено банк (хвиля 3). Плата платформи при компенсації не повертається (ПС-15).
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from audit.services import log
from integrations.base import IntegrationError
from integrations.signature import SignatureRequest, get_signer
from orders.models import Order, num

from .compensation_models import Compensation
from .models import Dispute, Trip, TripEvent

C = Compensation
CENT = Decimal("0.01")
KG = Decimal("0.001")
HUNDRED = Decimal(100)
SETTLEMENT_DAYS = 5  # строк підпису акта врегулювання (розділ 4.6)

# Які причини спору ведуть до компенсації: недостача й пошкодження — платить перевізник; простій —
# коригування до рахунку на фрахт
KIND_OF = {Dispute.Reason.SHORTAGE: C.Kind.SHORTAGE, Dispute.Reason.DAMAGE: C.Kind.DAMAGE,
           Dispute.Reason.IDLE: C.Kind.IDLE}
CLAIM_REASONS = (Dispute.Reason.SHORTAGE, Dispute.Reason.DAMAGE)


def money(v: Decimal) -> Decimal:
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def _s(value) -> str:
    """Decimal → рядок для знімка розрахунку (JSON); None → ""."""
    return "" if value is None else f"{value}"


# --- Розрахунки -----------------------------------------------------------------------------------

def freight_weight(trip: Trip):
    """Вага для фрахту за тонну після приймання (ПС-14): за вибором у замовленні — менша з двох ваг,
    вага вивантаження або завантаження. До приймання — None (фрахт рахується за планом)."""
    if trip.unloaded_t is None:
        return None
    basis = trip.allocation.order.freight_weight
    if trip.loaded_t is not None:
        if basis == Order.FreightWeight.LOADED:
            return trip.loaded_t
        if basis == Order.FreightWeight.MIN:
            return min(trip.loaded_t, trip.unloaded_t)
    return trip.unloaded_t


def shortage_calc(trip: Trip) -> dict | None:
    """Формула 4.2: недостача = вага завантаження − вага вивантаження (за талонами);
    допуск = вага завантаження × (норма убутку + похибка ваг); понад норму = max(0, недостача − допуск);
    компенсація = понад норму × ціна вантажу за т. Межа — вартість усієї недостачі (4.3).
    None — ваги ще немає."""
    if trip.loaded_t is None or trip.unloaded_t is None:
        return None
    order = trip.order
    shortage = trip.loaded_t - trip.unloaded_t
    norm, scale = trip.allocation.loss_norm_percent, order.scale_tolerance_percent  # норма — з договору
    tolerance = (trip.loaded_t * (norm + scale) / HUNDRED).quantize(KG, rounding=ROUND_HALF_UP)
    over = max(shortage - tolerance, Decimal("0"))
    price = trip.allocation.cargo_price_per_t  # ціна вантажу — з договору-заявки (хвиля 5)
    return {
        "loaded_t": trip.loaded_t, "unloaded_t": trip.unloaded_t,
        "loading_ticket": trip.loading_ticket, "unloading_ticket": trip.unloading_ticket,
        "shortage_t": shortage, "norm_percent": norm, "scale_percent": scale, "tolerance_t": tolerance,
        "over_t": over, "price_per_t": price,
        "amount": money(over * price) if price else None,
        "limit": money(max(shortage, Decimal(0)) * price) if price else None,
    }


def shortage_over_norm(trip: Trip) -> bool:
    """Чи є недостача понад допуск замовлення (для журналу приймання)."""
    calc = shortage_calc(trip)
    return bool(calc and calc["over_t"] > 0)


def cargo_value(trip: Trip):
    """Вартість вантажу рейсу за ціною з замовлення — межа компенсації пошкодження (4.3)."""
    price = trip.allocation.cargo_price_per_t
    weight = trip.loaded_t or trip.planned_t
    return money(weight * price) if price and weight else None


def _calc_snapshot(dispute: Dispute) -> tuple[dict, Decimal | None]:
    """Знімок розрахунку для документа й межа суми."""
    trip = dispute.trip
    if dispute.reason == Dispute.Reason.SHORTAGE:
        calc = shortage_calc(trip)
        if calc is None:
            return {}, None
        return {k: _s(v) for k, v in calc.items()}, calc["limit"]
    if dispute.reason == Dispute.Reason.DAMAGE:
        limit = cargo_value(trip)
        return {"loaded_t": _s(trip.loaded_t), "unloaded_t": _s(trip.unloaded_t),
                "price_per_t": _s(trip.allocation.cargo_price_per_t), "cargo_value": _s(limit),
                "damage_note": trip.damage_note[:1000]}, limit
    return {}, None


def _freight(trip: Trip) -> Decimal:
    from billing import services as billing  # billing залежить від trips, не навпаки

    return billing.amounts(trip)["freight"]


def _invoiced_idle(trip: Trip) -> Decimal:
    """Простій у рахунку на фрахт (рядок ТТН у рахунку й акті або старий рахунок за рейсом); рахунку ще немає —
    простій за кроками рейсу."""
    from billing.models import FreightBillLine, Invoice

    from .services import idle_time

    line = FreightBillLine.objects.filter(trip=trip, active=True).first()
    if line:
        return money(line.idle_sum)
    invoice = Invoice.objects.filter(trip=trip, kind=Invoice.Kind.FREIGHT).first()
    return money(invoice.idle_sum) if invoice else money(idle_time(trip)["amount"])


def split(comp: Compensation) -> None:
    """Скільки утримати з фрахту й скільки — окремою вимогою (4.3, 4.4). Поки лише записи для показу."""
    amount = comp.amount or Decimal("0")
    comp.withheld_amount = comp.separate_amount = Decimal("0.00")
    if comp.kind == C.Kind.IDLE or comp.payer != C.Payer.CARRIER:
        return  # коригування простою — до рахунку на фрахт, не утримання
    if comp.method == C.Method.WITHHOLD:
        comp.withheld_amount = min(amount, comp.freight_amount or Decimal("0"))
        comp.separate_amount = amount - comp.withheld_amount
    elif comp.method == C.Method.SEPARATE:
        comp.separate_amount = amount
    # страхове відшкодування: з фрахту не утримуємо, щоб замовник не отримав двічі (4.4)


# --- Документи й стани ----------------------------------------------------------------------------

def _number(trip: Trip) -> str:
    n = Compensation.objects.filter(trip=trip).count() + 1
    while Compensation.objects.filter(number=f"{trip.ttn_number}-К{n}").exists():
        n += 1
    return f"{trip.ttn_number}-К{n}"


def _payer(dispute: Dispute) -> str:
    """Платить сторона, проти якої вимога: другою стороною договору є перевізник, якщо спір відкрив не він."""
    return C.Payer.CUSTOMER if dispute.opened_role == Dispute.Role.CARRIER else C.Payer.CARRIER


def _event(trip_id: int, text: str, user=None, at=None) -> None:
    TripEvent.objects.create(trip_id=trip_id, kind=TripEvent.Kind.DISPUTE, at=at or timezone.now(),
                             note=text[:300], created_by=user if getattr(user, "is_authenticated", False) else None)


def _create(dispute: Dispute, **fields) -> Compensation:
    for _ in range(3):
        try:
            with transaction.atomic():
                return Compensation.objects.create(trip=dispute.trip, dispute=dispute, number=_number(dispute.trip),
                                                   **fields)
        except IntegrityError:
            existing = Compensation.objects.filter(dispute=dispute).first()
            if existing:
                return existing
    raise IntegrityError("Не вдалося підібрати номер документа, спробуйте ще раз.")


def can_claim(dispute: Dispute) -> bool:
    """Претензію перевізнику можна сформувати зі спору про недостачу чи пошкодження, поки спір триває,
    якщо вимога — до перевізника, її сума відома й претензії ще немає."""
    return (dispute.reason in CLAIM_REASONS and dispute.is_active and dispute.opened_role != Dispute.Role.CARRIER
            and not dispute.trip.allocation.own_fleet  # власний транспорт: претензії самому собі немає
            and bool(dispute.claim_amount) and not Compensation.objects.filter(dispute=dispute).exists())


@transaction.atomic
def form_claim(dispute: Dispute, user=None) -> Compensation:
    """Замовник формує претензію перевізнику з даних рейсу й спору (розділ 4.5). Сума — сума вимоги
    у спорі (вона й заморожена); розрахунок за формулою 4.2 — у знімку для документа."""
    dispute = Dispute.objects.select_for_update().select_related("trip__allocation__order").get(pk=dispute.pk)
    if dispute.reason not in CLAIM_REASONS:
        raise ValidationError("Претензію формують за спором про недостачу чи пошкодження вантажу.")
    if dispute.trip.allocation.own_fleet:
        raise ValidationError("Свій транспорт: замовник і перевізник — одна компанія, претензія не формується.")
    if dispute.opened_role == Dispute.Role.CARRIER:
        raise ValidationError("Претензію замовник пред'являє перевізнику, а цей спір відкрив перевізник.")
    if not dispute.is_active:
        raise ValidationError("Спір уже закрито — претензію не сформувати.")
    if Compensation.objects.filter(dispute=dispute).exists():
        raise ValidationError("Претензію за цим спором уже сформовано.")
    if not dispute.claim_amount:
        raise ValidationError("У спорі немає суми вимоги: для недостачі потрібна ціна вантажу в замовленні "
                              "й обидві ваги, для пошкодження — сума за актом чи доказами.")
    calc, limit = _calc_snapshot(dispute)
    now = timezone.now()
    comp = _create(dispute, kind=KIND_OF[dispute.reason], payer=C.Payer.CARRIER, calc=calc,
                   claimed_amount=dispute.claim_amount, limit_amount=limit, claim_at=now,
                   claim_by=user if getattr(user, "is_authenticated", False) else None,
                   method=C.Method.WITHHOLD)
    _event(dispute.trip_id, f"Сформовано претензію № {comp.number} перевізнику {dispute.trip.carrier}", user, now)
    log(user, "compensation_claim", comp, f"Претензія № {comp.number}: {comp.get_kind_display().lower()}",
        company=dispute.trip.order.customer)
    from notifications import events as notify

    notify.compensation_claim(comp, actor=user)
    return comp


def ensure_claim(dispute: Dispute, user=None) -> Compensation | None:
    """Спір про недостачу чи пошкодження відкрив замовник — претензія формується одразу."""
    if dispute.opened_role == Dispute.Role.CUSTOMER and can_claim(dispute):
        return form_claim(dispute, user)
    return None


def _settlement_amount(dispute: Dispute) -> Decimal | None:
    if dispute.state not in (Dispute.State.SETTLED, Dispute.State.RESOLVED) or dispute.decision_rejects:
        return None
    amount = dispute.decision_amount if dispute.decision_amount is not None else dispute.claim_amount
    return money(amount) if amount else None


def on_dispute_closed(dispute: Dispute, user=None) -> Compensation | None:
    """Спір закрито: із сумою — акт врегулювання (або коригування простою); без суми чи вимогу
    відхилено — претензія закривається. Викликається з trips.services._after_close."""
    if dispute.reason not in KIND_OF or dispute.trip.allocation.own_fleet:  # свій транспорт — без компенсацій
        return None
    comp = Compensation.objects.select_for_update().filter(dispute=dispute).first()
    amount = _settlement_amount(dispute)
    now = timezone.now()
    if amount is None:
        if comp and comp.state == C.State.CLAIM:
            comp.state = C.State.CANCELLED
            comp.save(update_fields=["state"])
            _event(dispute.trip_id, f"Претензію № {comp.number} закрито без компенсації: "
                                    f"{dispute.get_state_display().lower()}", user, now)
        return comp
    if comp and comp.state != C.State.CLAIM:
        return comp  # акт уже сформовано
    trip = Trip.objects.select_related("allocation__order").get(pk=dispute.trip_id)
    kind = KIND_OF[dispute.reason]
    payer = C.Payer.CARRIER if kind != C.Kind.IDLE else _payer(dispute)
    if kind == C.Kind.IDLE:
        calc, limit = {}, None
        invoiced = _invoiced_idle(trip)
        if payer == C.Payer.CARRIER:  # зменшення простою — не більше, ніж його нараховано
            amount = min(amount, invoiced)
        calc = {"invoiced_idle": _s(invoiced), "correction": _s(amount if payer == C.Payer.CUSTOMER else -amount)}
    else:
        if dispute.opened_role == Dispute.Role.CARRIER:
            return comp  # недостачу й пошкодження відшкодовує лише перевізник
        calc, limit = _calc_snapshot(dispute)
        if limit is not None and amount > limit:
            calc["limited_from"] = _s(amount)
            amount = limit  # не більше вартості втраченого чи ушкодженого вантажу (4.3)
    fields = dict(kind=kind, payer=payer, calc=calc, amount=amount, limit_amount=limit, state=C.State.SETTLEMENT,
                  freight_amount=_freight(trip), settlement_at=now,
                  settlement_due_at=now + datetime.timedelta(days=SETTLEMENT_DAYS),
                  invoiced_idle=money(Decimal(calc["invoiced_idle"])) if kind == C.Kind.IDLE else None)
    if comp is None:
        comp = _create(dispute, **fields)
    else:
        for k, v in fields.items():
            setattr(comp, k, v)
    split(comp)
    comp.save()
    label = "коригування простою" if kind == C.Kind.IDLE else "акт врегулювання"
    _event(trip.pk, f"Сформовано {label} № {comp.number}: {num(amount)} грн. Підписують замовник і перевізник.",
           user, now)
    log(user, "compensation_settlement", comp, f"{label.capitalize()} № {comp.number}: {amount} грн",
        company=trip.order.customer)
    from notifications import events as notify

    notify.compensation_settlement(comp, actor=user)
    return comp


@transaction.atomic
def set_method(comp: Compensation, method: str, user=None) -> Compensation:
    """Замовник обирає спосіб компенсації, поки акт ніхто не підписав (4.4)."""
    comp = Compensation.objects.select_for_update().select_related("trip__allocation__order").get(pk=comp.pk)
    if method not in C.Method.values:
        raise ValidationError("Оберіть спосіб компенсації.")
    if comp.kind == C.Kind.IDLE or comp.state != C.State.SETTLEMENT or comp.customer_signed_at or comp.carrier_signed_at:
        raise ValidationError("Спосіб змінюють лише в акті врегулювання недостачі чи пошкодження, доки його не підписано.")
    if method == C.Method.INSURANCE and not comp.trip.order.insured:
        raise ValidationError("Вантаж за цим замовленням не застраховано.")
    comp.method = method
    split(comp)
    comp.save(update_fields=["method", "withheld_amount", "separate_amount"])
    log(user, "compensation_method", comp, comp.get_method_display(), company=comp.trip.order.customer)
    return comp


SIDES = {"customer": "customer_signed_at", "carrier": "carrier_signed_at"}


def _finish(comp: Compensation, user=None, at=None, silence=False) -> None:
    comp.state = C.State.SIGNED
    comp.accepted_by_silence = silence
    comp.save(update_fields=["state", "accepted_by_silence"])
    note = " (рішення оператора прийнято мовчанням)" if silence else ""
    _event(comp.trip_id, f"Акт № {comp.number} підписано сторонами{note}. Компенсація: {num(comp.amount)} грн.", user, at)
    from notifications import events as notify

    notify.compensation_signed(comp, actor=user)
    if comp.kind == C.Kind.IDLE:
        # коригування рахунків (хвиля 6): підписаний акт коригування простою → коригування до рахунку на фрахт
        from billing import corrections

        corrections.after_idle_act_signed(comp, user)


@transaction.atomic
def sign_settlement(comp: Compensation, side: str, user=None) -> Compensation:
    """Підпис акта врегулювання стороною (customer / carrier) через адаптер підпису; поки — імітація.
    Підписали обидві — компенсація остаточна."""
    comp = Compensation.objects.select_for_update().select_related("trip__allocation__order").get(pk=comp.pk)
    field = SIDES.get(side)
    if field is None:
        raise ValidationError("Акт підписують замовник і перевізник.")
    if comp.state != C.State.SETTLEMENT:
        raise ValidationError("Немає акта, що чекає підпису.")
    if getattr(comp, field):
        raise ValidationError("Ви вже підписали цей акт.")
    try:
        signed = get_signer().sign(SignatureRequest(
            document_kind="settlement", document_id=comp.number, side=side, signer=user,
            payload={"number": comp.number, "amount": str(comp.amount), "method": comp.method},
        ))
    except IntegrationError as exc:
        raise ValidationError(f"Не вдалося підписати акт: {exc}") from exc
    setattr(comp, field, signed.signed_at)
    comp.save(update_fields=[field])
    who = "замовник" if side == "customer" else "перевізник"
    company = comp.trip.order.customer if side == "customer" else comp.trip.carrier
    _event(comp.trip_id, f"Акт № {comp.number} підписав {who} ({company})", user, signed.signed_at)
    log(user, "compensation_signed", comp, f"Акт № {comp.number} підписав {who}", company=company)
    if comp.customer_signed_at and comp.carrier_signed_at:
        _finish(comp, user, signed.signed_at)
    return comp


def accept_overdue_settlements(now=None) -> int:
    """Акт за рішенням оператора, який сторони не підписали за SETTLEMENT_DAYS днів, вважається
    прийнятим (рішення рекомендаційне, мовчання = прийнято; розділ 4.6, ПС-9). Акт, погоджений самими
    сторонами в спорі, чекає підписів без строку."""
    now = now or timezone.now()
    done = 0
    qs = Compensation.objects.filter(state=C.State.SETTLEMENT, settlement_due_at__lte=now,
                                     dispute__state=Dispute.State.RESOLVED)
    for pk in qs.values_list("pk", flat=True):
        with transaction.atomic():
            comp = Compensation.objects.select_for_update().get(pk=pk)
            if comp.state != C.State.SETTLEMENT:
                continue
            _finish(comp, at=now, silence=True)
            done += 1
    return done


# --- Показ у «Фінансах» і документах -------------------------------------------------------------

def finance_info(trip: Trip) -> dict | None:
    """Компенсації рейсу для «Фінансів» — ЛИШЕ показ (реального утримання з резерву немає до банку):
    withheld — утримано за підписаними актами; pending — за актами, що ще не підписані;
    payout — фрахт мінус обидва; refund — повертається замовнику з резерву; separate — окремою вимогою;
    idle_correction — коригування простою (+ доплата замовника, − зменшення). None — компенсацій немає."""
    items = [c for c in trip.compensations.all() if c.is_settled]
    if not items:
        return None
    withheld = sum((c.withheld_amount for c in items if c.state == C.State.SIGNED), Decimal("0.00"))
    pending = sum((c.withheld_amount for c in items if c.state == C.State.SETTLEMENT), Decimal("0.00"))
    separate = sum((c.separate_amount for c in items), Decimal("0.00"))
    # коригування рахунків (хвиля 6): підписаний акт простою вже відображено коригуванням до рахунку — не двічі
    idle = sum(((c.amount if c.payer == C.Payer.CUSTOMER else -c.amount) for c in items
                if c.kind == C.Kind.IDLE and not c.invoice_corrections.exists()), Decimal("0.00"))
    freight = _freight(trip)
    return {"withheld": withheld, "pending": pending, "payout": max(freight - withheld - pending, Decimal("0.00")),
            "refund": withheld + pending, "separate": separate, "idle_correction": idle,
            "final": all(c.state == C.State.SIGNED for c in items), "count": len(items)}


def _party(company) -> dict:
    return {"title": str(company), "code": company.code, "address": company.legal_address,
            "iban": company.iban, "bank": company.bank_name, "email": company.email, "phone": company.phone}


def document(comp: Compensation) -> dict:
    """Дані для друкованих форм: претензії, акта врегулювання чи коригування простою."""
    from billing.models import FreightBillLine, Invoice

    trip, dispute = comp.trip, comp.dispute
    order, a = trip.order, trip.allocation
    line = FreightBillLine.objects.filter(trip=trip, active=True).select_related("bill").first()
    if line:  # рахунок і акт на фрахт з вибраних ТТН
        freight_invoice = {"number": line.bill.invoice_number, "date": line.bill.date}
    else:  # старий рахунок на фрахт за рейсом
        invoice = Invoice.objects.filter(trip=trip, kind=Invoice.Kind.FREIGHT).first()
        freight_invoice = {"number": invoice.number, "date": invoice.date} if invoice else None
    return {
        "id": comp.id, "number": comp.number, "kind": comp.kind, "kind_display": comp.get_kind_display(),
        "state": comp.state, "state_display": comp.get_state_display(),
        "payer": comp.payer, "payer_display": comp.get_payer_display(),
        "customer": _party(order.customer), "carrier": _party(a.carrier),
        "trip": {"id": trip.id, "ttn_number": trip.ttn_number, "date": trip.date, "order_id": order.id,
                 "order_number": order.number, "cargo_name": order.cargo_name,
                 "route": f"{order.loading_point.name} — {order.unloading_point.name}",
                 "tractor": trip.tractor.plate, "trailer": trip.trailer.plate if trip.trailer_id else "",
                 "driver": trip.driver.full_name if trip.driver_id else "",
                 "delivered_at": trip.delivered_at, "damage_note": trip.damage_note},
        "contract_number": a.contract_number,
        "freight_invoice": freight_invoice,
        "dispute": {
            "id": dispute.id, "reason_display": dispute.get_reason_display(), "description": dispute.description,
            "opened_company": str(dispute.opened_company), "opened_role_display": dispute.get_opened_role_display(),
            "created_at": dispute.created_at, "state_display": dispute.get_state_display(),
            "response_due_at": dispute.response_due_at, "response": dispute.response,
            "response_display": dispute.get_response_display(), "response_text": dispute.response_text,
            "responded_at": dispute.responded_at, "resolution": dispute.resolution if dispute.decided_at else "",
            "decided_at": dispute.decided_at, "settled_by_parties": dispute.state == Dispute.State.SETTLED,
            "attachments": [a.filename for a in dispute.attachments.all()],
        },
        "calc": comp.calc, "claimed_amount": comp.claimed_amount, "amount": comp.amount,
        "limit_amount": comp.limit_amount, "method": comp.method, "method_display": comp.get_method_display(),
        "freight_amount": comp.freight_amount, "withheld_amount": comp.withheld_amount,
        "separate_amount": comp.separate_amount, "invoiced_idle": comp.invoiced_idle,
        "claim_at": comp.claim_at, "settlement_at": comp.settlement_at, "settlement_due_at": comp.settlement_due_at,
        "customer_signed_at": comp.customer_signed_at, "carrier_signed_at": comp.carrier_signed_at,
        "accepted_by_silence": comp.accepted_by_silence, "insured": order.insured,
    }
