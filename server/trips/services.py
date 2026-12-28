"""Перебіг рейсу: прибув → завантажено → прибув на вивантаження → вивантажено.

Ці самі функції викликатиме застосунок водія (Д-2) і кабінети відправника/одержувача
(В-3, О-3). Кожен крок пише подію в журнал рейсу.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import log
from integrations.base import IntegrationError
from integrations.signature import SignatureRequest, get_signer
from orders.models import Order

from .models import Dispute, Trip, TripEvent, order_progress

# Норма природної втрати (недостачі) зерна при перевезенні — 0,5 % від обсягу
SHORTAGE_NORM = Decimal("0.005")

S = Trip.Status


def _move(trip: Trip, expected: str, new: str, user=None, note: str = "", at=None) -> Trip:
    if trip.status != expected:
        raise ValidationError(
            f"{trip}: зараз «{trip.get_status_display()}», а цей крок можливий зі статусу "
            f"«{S(expected).label}»."
        )
    trip.status = new
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.STATUS, status=new,
                             at=at or timezone.now(), note=note, created_by=user)
    return trip


@transaction.atomic
def arrive_loading(trip: Trip, user=None, at=None) -> Trip:
    """Водій: «Я на місці» на завантаженні."""
    at = at or timezone.now()
    _move(trip, S.PLANNED, S.LOADING, user, "Прибув на завантаження", at)
    trip.arrived_loading_at = at
    trip.save(update_fields=["status", "arrived_loading_at"])
    return trip


@transaction.atomic
def load(trip: Trip, loaded_t: Decimal, ticket: str = "", user=None, at=None, eta=None) -> Trip:
    """Відправник або водій: «Завантажено» з вагою за талоном. ТТН фіксується."""
    at = at or timezone.now()
    if not loaded_t or loaded_t <= 0:
        raise ValidationError("Вкажіть вагу нетто за талоном зважування.")
    _move(trip, S.LOADING, S.IN_TRANSIT, user, f"Завантажено {loaded_t} т, талон {ticket}".strip(), at)
    trip.loaded_t, trip.loading_ticket = Decimal(loaded_t), ticket
    trip.departed_loading_at, trip.eta_unloading_at = at, eta
    trip.ttn_data = trip.build_ttn()
    trip.save(update_fields=["status", "loaded_t", "loading_ticket", "departed_loading_at",
                             "eta_unloading_at", "ttn_data"])
    return trip


@transaction.atomic
def arrive_unloading(trip: Trip, user=None, at=None) -> Trip:
    at = at or timezone.now()
    _move(trip, S.IN_TRANSIT, S.UNLOADING, user, "Прибув на вивантаження", at)
    trip.arrived_unloading_at = at
    trip.save(update_fields=["status", "arrived_unloading_at"])
    return trip


@transaction.atomic
def deliver(trip: Trip, unloaded_t: Decimal, ticket: str = "", user=None, at=None, damage_note: str = "") -> Trip:
    """Одержувач: приймання за вагою (і, за потреби, зауваження до акта). Може завершити все замовлення."""
    at = at or timezone.now()
    if not unloaded_t or unloaded_t <= 0:
        raise ValidationError("Вкажіть вагу нетто на вивантаженні.")
    unloaded_t = Decimal(unloaded_t)
    note = f"Вивантажено {unloaded_t} т, талон {ticket}".strip()
    if trip.loaded_t and unloaded_t < trip.loaded_t * (1 - SHORTAGE_NORM):
        note += f"; недостача {trip.loaded_t - unloaded_t} т понад норму"
    if damage_note:
        note += "; є зауваження в акті"
    _move(trip, S.UNLOADING, S.DELIVERED, user, note, at)
    trip.unloaded_t, trip.unloading_ticket, trip.delivered_at = unloaded_t, ticket, at
    trip.damage_note = damage_note
    trip.save(update_fields=["status", "unloaded_t", "unloading_ticket", "delivered_at", "damage_note"])
    complete_order_if_done(trip.order)
    return trip


def complete_order_if_done(order: Order) -> bool:
    """Замовлення виконано, коли доставлено весь обсяг з урахуванням норми недостачі
    або всі розподілені рейси доставлено."""
    if order.status != Order.Status.IN_PROGRESS:
        return False
    p = order_progress(order)
    all_trips_done = p["delivered_trips"] >= order.allocated_trips > 0
    if p["delivered_t"] >= order.total_t * (1 - SHORTAGE_NORM) or all_trips_done:
        order.status = Order.Status.COMPLETED
        order.save(update_fields=["status", "updated_at"])
        return True
    return False


# --- Простої на точках (розділ 5 структури) ---------------------------------------------------

IDLE_STEP_MIN = 15  # понаднормовий час рахуємо повними чвертями години
_CENT = Decimal("0.01")


def _idle_point(arrived, departed, free_hours: Decimal, rate: Decimal, now=None) -> dict:
    """Простій на одній точці. Час на точці = виїзд − прибуття; понад норму — округлено вниз до 15 хв.

    Поки машина ще на точці (виїзду немає), понаднормовий час не остаточний: over_hours = None,
    а elapsed_min показує, скільки вона стоїть зараз.
    """
    result = {"arrived_at": arrived, "departed_at": departed, "stay_min": None, "elapsed_min": None,
              "over_hours": None, "amount": None}
    if arrived is None:
        return result
    if departed is None:
        result["elapsed_min"] = max(int(((now or timezone.now()) - arrived).total_seconds() // 60), 0)
        return result
    stay_min = max(int((departed - arrived).total_seconds() // 60), 0)
    over_min = max(stay_min - int(free_hours * 60), 0)
    over_hours = Decimal(over_min // IDLE_STEP_MIN * IDLE_STEP_MIN) / 60  # 0, 0.25, 0.5 …
    result |= {"stay_min": stay_min, "over_hours": over_hours,
               "amount": (over_hours * rate).quantize(_CENT)}
    return result


def idle_time(trip: Trip, now=None) -> dict:
    """Простої рейсу на завантаженні й вивантаженні за умовами замовлення.

    Час — з кроків рейсу: завантаження — від «прибув» до «завантажено/виїхав», вивантаження — від
    «прибув на вивантаження» до «вивантажено» (приймання). final=True, коли обидва простої відомі
    (рейс доставлено) — тоді сума йде окремим рядком у рахунок на фрахт.
    """
    order = trip.order
    free, rate = order.free_hours, order.idle_rate
    loading = _idle_point(trip.arrived_loading_at, trip.departed_loading_at, free, rate, now)
    unloading = _idle_point(trip.arrived_unloading_at, trip.delivered_at, free, rate, now)
    parts = [p for p in (loading, unloading) if p["over_hours"] is not None]
    return {
        "free_hours": free,
        "rate": rate,
        "loading": loading,
        "unloading": unloading,
        "over_hours": sum((p["over_hours"] for p in parts), Decimal(0)),
        "amount": sum((p["amount"] for p in parts), Decimal("0.00")),
        "final": loading["over_hours"] is not None and unloading["over_hours"] is not None,
    }


def report_delay(trip: Trip, minutes: int, reason: str, user=None, at=None, client_id: str = "") -> TripEvent:
    if trip.status not in Trip.ACTIVE + [S.PLANNED]:
        raise ValidationError("Затримку можна повідомити лише для рейсу, що ще не завершено.")
    if trip.eta_unloading_at:
        trip.eta_unloading_at += datetime.timedelta(minutes=minutes)
        trip.save(update_fields=["eta_unloading_at"])
    return TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.DELAY, at=at or timezone.now(),
                                    delay_min=minutes, note=reason, created_by=user, client_id=client_id)


INCIDENT_DEFAULT_NOTE = {
    TripEvent.Kind.ACCIDENT: "ДТП",
    TripEvent.Kind.BREAKDOWN: "Поломка",
    TripEvent.Kind.LOADING_ISSUE: "Проблема на завантаженні",
    TripEvent.Kind.UNLOADING_ISSUE: "Проблема на вивантаженні",
}


def report_incident(trip: Trip, kind: str, note: str = "", photo=None, user=None, at=None,
                    client_id: str = "") -> TripEvent:
    """Д-4. Інцидент у рейсі: ДТП, поломка, проблема на завантаженні/вивантаженні (черга, відмова) чи інше.

    Пишеться в журнал рейсу — його бачать перевізник, замовник, відправник і одержувач.
    Статус рейсу не змінюється: що робити далі, вирішують диспетчер і сторони (за потреби — спір).
    """
    if kind not in TripEvent.INCIDENT_KINDS:
        raise ValidationError("Невідомий вид проблеми.")
    if trip.status not in Trip.ACTIVE + [S.PLANNED]:
        raise ValidationError("Про проблему можна повідомити лише в рейсі, що ще не завершено.")
    note = (note or "").strip()
    if kind == TripEvent.Kind.INCIDENT and not note and not photo:
        raise ValidationError("Опишіть, що сталося.")
    event = TripEvent.objects.create(
        trip=trip, kind=kind, at=at or timezone.now(), note=(note or INCIDENT_DEFAULT_NOTE.get(kind, ""))[:300],
        photo=photo or "", created_by=user, client_id=client_id,
    )
    if kind in TripEvent.URGENT_KINDS:
        log(user, "trip_incident", trip, f"{event.get_kind_display()}: {event.note}"[:300],
            company=trip.allocation.carrier)
    return event


SIGN_SIDES = {
    # сторона: (поле, з якого статусу можна, підпис у журналі)
    "shipper": ("signed_shipper_at", {S.IN_TRANSIT, S.UNLOADING, S.DELIVERED}, "Е-ТТН підписав вантажовідправник"),
    "driver": ("signed_driver_at", {S.IN_TRANSIT, S.UNLOADING, S.DELIVERED}, "Е-ТТН підписав водій"),
    "consignee": ("signed_consignee_at", {S.DELIVERED}, "Е-ТТН і акт приймання підписав вантажоодержувач"),
}


@transaction.atomic
def sign_ttn(trip: Trip, side: str, user=None) -> Trip:
    """Підпис е-ТТН стороною через адаптер підпису (integrations.signature).

    За замовчуванням адаптер — імітація (позначка часу); Дія.Підпис / ID.GOV.UA вмикаються
    налаштуванням INTEGRATION_SIGNATURE_BACKEND.
    """
    field, allowed, label = SIGN_SIDES[side]
    if getattr(trip, field):
        raise ValidationError("Ця сторона вже підписала документ.")
    if trip.status not in allowed:
        raise ValidationError(
            "Е-ТТН підписують після завантаження." if side != "consignee"
            else "Одержувач підписує після приймання вантажу."
        )
    try:
        signed = get_signer().sign(SignatureRequest(
            document_kind="ttn", document_id=str(trip.ttn_number), side=side, signer=user,
            payload=trip.ttn_data or {},
        ))
    except IntegrationError as exc:
        raise ValidationError(f"Не вдалося підписати е-ТТН: {exc}") from exc
    at = signed.signed_at
    setattr(trip, field, at)
    trip.save(update_fields=[field])
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=at, note=label, created_by=user)
    return trip


# --- Спори (ОП-3) ----------------------------------------------------------------------------

def _short(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


@transaction.atomic
def open_dispute(trip: Trip, company, role: str, reason: str, description: str, user=None) -> Dispute:
    """Учасник рейсу відкриває спір. Рейс переходить у «Спір»; попередній статус запам'ятовується,
    щоб повернути його після рішення оператора. Хто має право (роль у рейсі) — перевіряє виклик."""
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if trip.status not in Dispute.ALLOWED_TRIP_STATUSES:
        raise ValidationError(
            "Спір можна відкрити, коли машина вже на завантаженні: на завантаженні, у дорозі, "
            "на розвантаженні або після доставки."
            if trip.status != S.DISPUTE else "За цим рейсом уже відкрито спір."
        )
    if trip.disputes.filter(state__in=Dispute.ACTIVE).exists():
        raise ValidationError("За цим рейсом уже відкрито спір.")
    if reason not in Dispute.Reason.values:
        raise ValidationError("Оберіть причину спору.")
    if role not in Dispute.Role.values:
        raise ValidationError("Невідома роль у рейсі.")
    description = (description or "").strip()
    if len(description) < 5:
        raise ValidationError("Опишіть, що сталося.")

    dispute = Dispute.objects.create(
        trip=trip, opened_by=user if getattr(user, "is_authenticated", False) else None,
        opened_company=company, opened_role=role, reason=reason, description=description[:5000],
        previous_status=trip.status,
    )
    trip.status = S.DISPUTE
    trip.save(update_fields=["status"])
    label = Dispute.Reason(reason).label
    TripEvent.objects.create(
        trip=trip, kind=TripEvent.Kind.STATUS, status=S.DISPUTE, at=timezone.now(),
        note=_short(f"Відкрито спір ({Dispute.Role(role).label.lower()}, {company}): {label}. {description}"),
        created_by=dispute.opened_by,
    )
    log(user, "dispute_opened", dispute, f"{label}: {_short(description, 200)}", company=company)
    return dispute


@transaction.atomic
def take_dispute(dispute: Dispute, user=None) -> Dispute:
    """Оператор узяв спір у розгляд."""
    dispute = Dispute.objects.select_for_update().get(pk=dispute.pk)
    if dispute.state != Dispute.State.OPEN:
        raise ValidationError("У розгляд можна взяти лише відкритий спір.")
    dispute.state = Dispute.State.REVIEW
    dispute.save(update_fields=["state"])
    TripEvent.objects.create(trip=dispute.trip, kind=TripEvent.Kind.NOTE, at=timezone.now(),
                             note="Оператор платформи взяв спір у розгляд", created_by=user)
    log(user, "dispute_review", dispute, company=dispute.opened_company)
    return dispute


@transaction.atomic
def resolve_dispute(dispute: Dispute, resolution: str, user=None, reject: bool = False) -> Dispute:
    """Рішення оператора (обов'язковий текст). Рейс повертається в статус до спору.
    Гроші за рішенням поки не розподіляються — лише фіксуємо рішення."""
    dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=dispute.pk)
    if not dispute.is_active:
        raise ValidationError("Рішення за цим спором уже ухвалено.")
    resolution = (resolution or "").strip()
    if not resolution:
        raise ValidationError("Напишіть текст рішення.")
    now = timezone.now()
    dispute.state = Dispute.State.REJECTED if reject else Dispute.State.RESOLVED
    dispute.resolution, dispute.resolved_by, dispute.resolved_at = resolution, user, now
    dispute.save(update_fields=["state", "resolution", "resolved_by", "resolved_at"])

    trip = Trip.objects.select_for_update().get(pk=dispute.trip_id)
    verdict = "Спір відхилено" if reject else "Спір вирішено"
    if trip.status == S.DISPUTE:
        trip.status = dispute.previous_status
        trip.save(update_fields=["status"])
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.STATUS, status=trip.status, at=now,
                             note=_short(f"{verdict}: {resolution}"), created_by=user)
    log(user, "dispute_rejected" if reject else "dispute_resolved", dispute, _short(resolution, 200),
        company=dispute.opened_company)
    if trip.status == S.DELIVERED:
        # поки рейс був у спорі, замовлення не могло завершитися за ним
        complete_order_if_done(trip.order)
    return dispute
