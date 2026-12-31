"""Перебіг рейсу: прибув → завантажено → прибув на вивантаження → вивантажено.

Ці самі функції викликатиме застосунок водія (Д-2) і кабінети відправника/одержувача
(В-3, О-3). Кожен крок пише подію в журнал рейсу.
"""

import datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import log
from companies.models import Company
from integrations.base import IntegrationError
from integrations.signature import SignatureRequest, get_signer
from integrations import outbox as integration_outbox  # інтеграції: події для облікових систем
from notifications import events as notify
from orders.models import Offer, Order, num

from .models import Dispute, SiteReport, Trip, TripEvent, dispute_acceptance_days, dispute_response_days, order_progress
from .models import shortage_dispute_hours, shortage_dispute_until  # строк спору про недостачу (хвиля 4)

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
    integration_outbox.trip_event(trip, "trip.status_changed")  # інтеграції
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
    integration_outbox.trip_event(trip, "trip.weight_recorded")  # інтеграції
    return trip


@transaction.atomic
def arrive_unloading(trip: Trip, user=None, at=None) -> Trip:
    at = at or timezone.now()
    _move(trip, S.IN_TRANSIT, S.UNLOADING, user, "Прибув на вивантаження", at)
    trip.arrived_unloading_at = at
    trip.save(update_fields=["status", "arrived_unloading_at"])
    return trip


@transaction.atomic
def deliver(trip: Trip, unloaded_t: Decimal, ticket: str = "", user=None, at=None, damage_note: str = "",
            notify_parties: bool = True) -> Trip:
    """Одержувач: приймання за вагою (і, за потреби, зауваження до акта). Може завершити все замовлення."""
    at = at or timezone.now()
    if not unloaded_t or unloaded_t <= 0:
        raise ValidationError("Вкажіть вагу нетто на вивантаженні.")
    unloaded_t = Decimal(unloaded_t)
    note = f"Вивантажено {unloaded_t} т, талон {ticket}".strip()
    if trip.loaded_t and unloaded_t < trip.loaded_t * (1 - trip.allocation.loss_norm_percent / 100):
        # норма убутку — із замовлення або довідника вантажів (ПС-11)
        note += f"; недостача {trip.loaded_t - unloaded_t} т понад норму"
    if damage_note:
        note += "; є зауваження в акті"
    _move(trip, S.UNLOADING, S.DELIVERED, user, note, at)
    trip.unloaded_t, trip.unloading_ticket, trip.delivered_at = unloaded_t, ticket, at
    trip.damage_note = damage_note
    fields = ["status", "unloaded_t", "unloading_ticket", "delivered_at", "damage_note"]
    if trip.incident_since is not None:  # вантаж прийнято — інцидент позаду
        trip.incident_since, trip.incident_note = None, ""
        fields += ["incident_since", "incident_note"]
    trip.save(update_fields=fields)
    integration_outbox.trip_event(trip, "trip.weight_recorded")  # інтеграції
    complete_order_if_done(trip.order, at=at, notify_parties=notify_parties)
    return trip


# --- Завершення й скасування замовлення (хвиля В) ---------------------------------------------

def completion_tolerance() -> Decimal:
    """Допуск недобору ваги для автоматичного завершення: 2 % обсягу (налаштування
    ORDER_COMPLETION_TOLERANCE_PERCENT). Вантажівки ніколи не беруть рівно план: 12 × 25 т дають
    295–305 т, і замовлення не має «висіти» через 3 т недобору."""
    return Decimal(str(getattr(settings, "ORDER_COMPLETION_TOLERANCE_PERCENT", 2))) / 100


OPEN_TRIP = [S.PLANNED, *Trip.ACTIVE]  # рейси, що ще можуть змінити підсумок


def completion_state(order: Order) -> dict:
    """Чи можна закрити замовлення і що заважає.

    auto — умова автоматичного завершення: усі рейси в кінцевих станах (доставлено або скасовано),
    немає відкритих спорів, і або доставлено ≥ обсяг × (1 − допуск), або доставлено стільки рейсів,
    скільки заплановано за всіма договорами-заявками.
    can_complete — замовник може завершити вручну (з причиною): рейси закінчено, спорів немає,
    хоч один рейс доставлено, але вага не добрана — нових рейсів не буде.
    can_cancel — замовник може скасувати: на замовлення ще не призначено жодного рейсу.
    """
    trips = Trip.objects.filter(allocation__order=order)
    p = order_progress(order)
    open_trips = trips.filter(status__in=OPEN_TRIP).count()
    open_disputes = Dispute.objects.filter(trip__allocation__order=order, state__in=Dispute.ACTIVE).count()
    live_trips = trips.exclude(status=S.CANCELLED).count()
    allocated = order.allocated_trips
    by_weight = p["delivered_t"] >= order.total_t * (1 - completion_tolerance())
    by_trips = allocated > 0 and p["delivered_trips"] >= allocated
    finished = open_trips == 0 and open_disputes == 0
    active = order.status in (Order.Status.CONTRACTING, Order.Status.IN_PROGRESS)
    blockers = []
    if open_trips:
        blockers.append(f"незавершених рейсів: {open_trips}")
    if open_disputes:
        blockers.append(f"відкритих спорів: {open_disputes}")
    return {
        "auto": order.status == Order.Status.IN_PROGRESS and finished and p["delivered_trips"] > 0
        and (by_weight or by_trips),
        "can_complete": active and finished and p["delivered_trips"] > 0,
        "can_cancel": order.status not in Order.CLOSED and live_trips == 0,
        "blockers": blockers,
        "delivered_t": p["delivered_t"],
        "delivered_trips": p["delivered_trips"],
        "allocated_trips": allocated,
        "tolerance_percent": completion_tolerance() * 100,
    }


def _close(order: Order, status: str, reason: str, user=None, at=None) -> Order:
    order.status = status
    order.closed_at = at or timezone.now()
    order.closed_by = user if getattr(user, "is_authenticated", False) else None
    order.close_reason = reason[:500]
    order.save(update_fields=["status", "closed_at", "closed_by", "close_reason", "updated_at"])
    integration_outbox.order_event(order, f"order.{status}")  # інтеграції: order.completed / order.cancelled
    return order


def order_carriers(order: Order, with_offers: bool = False):
    """Перевізники з частиною замовлення (договором); with_offers — ще й ті, хто подав пропозицію
    (крім відкликаних). Без повторів."""
    ids = set(order.allocations.filter(own_fleet=False).values_list("carrier_id", flat=True))  # без свого транспорту
    if with_offers:
        ids |= set(order.offers.exclude(status=Offer.Status.WITHDRAWN).values_list("carrier_id", flat=True))
    return list(Company.objects.filter(pk__in=ids).order_by("name"))


def complete_order_if_done(order: Order, at=None, notify_parties: bool = True) -> bool:
    """Автоматичне завершення (див. completion_state). Викликається, коли рейс доставлено, скасовано
    або вирішено спір. Пише журнал і сповіщає замовника й перевізників."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        state = completion_state(order)
        if not state["auto"]:
            return False
        reason = (f"Автоматично: доставлено {num(state['delivered_t'])} т з {num(order.total_t)} т, "
                  f"{state['delivered_trips']} з {state['allocated_trips']} рейсів")
        _close(order, Order.Status.COMPLETED, reason, at=at)
        log(None, "order_completed", order, reason, company=order.customer)
        if notify_parties:  # демо-дані (load_demo_trips) сповіщень не шлють
            notify.order_closed(order, order_carriers(order), actor=None)
    return True


@transaction.atomic
def complete_order(order: Order, reason: str, user=None) -> Order:
    """Замовник завершує замовлення вручну: вага не добрана, але нових рейсів не буде.
    Причина обов'язкова й іде в журнал."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    reason = " ".join((reason or "").split())
    if len(reason) < 5:
        raise ValidationError("Напишіть причину: чому замовлення завершується без повного обсягу.")
    if order.status in Order.CLOSED:
        raise ValidationError(f"Замовлення №{order.number} вже {order.get_status_display().lower()}.")
    state = completion_state(order)
    if not state["can_complete"]:
        if state["blockers"]:
            raise ValidationError("Завершити поки не можна: " + "; ".join(state["blockers"]) + ".")
        raise ValidationError("Завершити можна замовлення, за яким уже доставлено хоч один рейс. "
                              "Якщо рейсів не було — скасуйте замовлення.")
    _close(order, Order.Status.COMPLETED, reason, user)
    log(user, "order_completed", order,
        f"Замовлення №{order.number} завершено вручну: доставлено {num(state['delivered_t'])} т з "
        f"{num(order.total_t)} т. Причина: {reason}", company=order.customer)
    return order


@transaction.atomic
def cancel_order(order: Order, reason: str, user=None) -> Order:
    """Замовник скасовує замовлення, доки на нього не призначено жодного рейсу.
    Нові пропозиції відхиляються; причина обов'язкова й іде в журнал."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    reason = " ".join((reason or "").split())
    if len(reason) < 5:
        raise ValidationError("Напишіть причину скасування.")
    if order.status in Order.CLOSED:
        raise ValidationError(f"Замовлення №{order.number} вже {order.get_status_display().lower()}.")
    if not completion_state(order)["can_cancel"]:
        raise ValidationError("На замовлення вже призначено рейси: скасувати його не можна. Перевізник "
                              "скасовує заплановані рейси, після цього замовлення можна завершити.")
    order.offers.filter(status=Offer.Status.PENDING).update(status=Offer.Status.REJECTED)
    _close(order, Order.Status.CANCELLED, reason, user)
    log(user, "order_cancelled", order, f"Замовлення №{order.number} скасовано. Причина: {reason}",
        company=order.customer)
    return order


# --- Простої на точках (розділ 5 структури) ---------------------------------------------------

IDLE_STEP_MIN = 15  # понаднормовий час рахуємо повними чвертями години
_CENT = Decimal("0.01")


def _idle_point(arrived, departed, free_hours: Decimal, rate: Decimal, now=None, alerts=(), idle_from=None) -> dict:
    """Простій на одній точці. Час на точці = виїзд − прибуття; понад норму — округлено вниз до 15 хв.

    free_hours і rate — норма цієї точки (у замовленні окремо для завантаження й вивантаження).
    Поки машина ще на точці (виїзду немає), понаднормовий час не остаточний: over_hours = None,
    а elapsed_min показує, скільки вона стоїть зараз.
    """
    result = {"arrived_at": arrived, "departed_at": departed, "free_hours": free_hours, "rate": rate,
              "stay_min": None, "elapsed_min": None, "over_hours": None, "amount": None, "air_alert": False,
              "idle_from": None}
    if arrived is None:
        return result
    # ПС-17: під час стоянки була повітряна тривога — простій рахується, але з позначкою
    result["air_alert"] = any(arrived <= at and (departed is None or at <= departed) for at in alerts)
    # Черга (хвиля 2, таблиця 1.5): у точці зі слотами простій рахується від слоту чи виклику, а не від прибуття
    start = idle_from or arrived
    result["idle_from"] = start
    if departed is None:
        result["elapsed_min"] = max(int(((now or timezone.now()) - start).total_seconds() // 60), 0)
        return result
    stay_min = max(int((departed - start).total_seconds() // 60), 0)
    over_min = max(stay_min - int(free_hours * 60), 0)
    over_hours = Decimal(over_min // IDLE_STEP_MIN * IDLE_STEP_MIN) / 60  # 0, 0.25, 0.5 …
    result |= {"stay_min": stay_min, "over_hours": over_hours,
               "amount": (over_hours * rate).quantize(_CENT)}
    return result


def idle_time(trip: Trip, now=None, with_alerts: bool = False) -> dict:
    """Простої рейсу на завантаженні й вивантаженні за умовами замовлення (норма й ставка — окремо
    для кожної точки, у словнику точки: free_hours, rate).

    Час — з кроків рейсу: завантаження — від «прибув» до «завантажено/виїхав», вивантаження — від
    «прибув на вивантаження» до «вивантажено» (приймання). final=True, коли обидва простої відомі
    (рейс доставлено) — тоді сума йде окремим рядком у рахунок на фрахт.
    """
    terms = trip.allocation  # норма й ставка простою — з договору-заявки (узгодження, хвиля 5)
    # Позначки тривоги — окремим запитом, лише коли їх просять (картка рейсу): «Фінанси» й звіти
    # рахують простій для тисяч рейсів і зайвого запиту на кожен не роблять.
    alerts = list(trip.events.filter(air_alert=True).values_list("at", flat=True)) \
        if with_alerts and trip.arrived_loading_at and trip.pk else []
    from queues.services import idle_starts  # черга (хвиля 2): простій від слоту, таблиця 1.5
    starts = idle_starts(trip)
    loading = _idle_point(trip.arrived_loading_at, trip.departed_loading_at,
                          terms.loading_free_hours, terms.loading_idle_rate, now, alerts, starts.get("loading"))
    unloading = _idle_point(trip.arrived_unloading_at, trip.delivered_at,
                            terms.unloading_free_hours, terms.unloading_idle_rate, now, alerts, starts.get("unloading"))
    parts = [p for p in (loading, unloading) if p["over_hours"] is not None]
    return {
        "loading": loading,
        "unloading": unloading,
        "over_hours": sum((p["over_hours"] for p in parts), Decimal(0)),
        "amount": sum((p["amount"] for p in parts), Decimal("0.00")),
        "final": loading["over_hours"] is not None and unloading["over_hours"] is not None,
        "air_alert": loading["air_alert"] or unloading["air_alert"],
    }


def report_delay(trip: Trip, minutes: int, reason: str, user=None, at=None, client_id: str = "",
                 air_alert: bool = False) -> TripEvent:
    """Затримка зсуває ETA. air_alert — причина «повітряна тривога» (ПС-17): простій рахується як
    звичайно, але позначається в журналі й у простої."""
    if trip.status not in Trip.ACTIVE + [S.PLANNED]:
        raise ValidationError("Затримку можна повідомити лише для рейсу, що ще не завершено.")
    if trip.eta_unloading_at:
        trip.eta_unloading_at += datetime.timedelta(minutes=minutes)
        trip.save(update_fields=["eta_unloading_at"])
    return TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.DELAY, at=at or timezone.now(),
                                    delay_min=minutes, note=reason, created_by=user, client_id=client_id,
                                    air_alert=bool(air_alert))


INCIDENT_DEFAULT_NOTE = {
    TripEvent.Kind.ACCIDENT: "ДТП",
    TripEvent.Kind.BREAKDOWN: "Поломка",
    TripEvent.Kind.LOADING_ISSUE: "Проблема на завантаженні",
    TripEvent.Kind.UNLOADING_ISSUE: "Проблема на вивантаженні",
}


def report_incident(trip: Trip, kind: str, note: str = "", photo=None, user=None, at=None,
                    client_id: str = "", air_alert: bool = False) -> TripEvent:
    """Д-4. Інцидент у рейсі: ДТП, поломка, проблема на завантаженні/вивантаженні (черга, відмова) чи інше.

    Пишеться в журнал рейсу — його бачать перевізник, замовник, відправник і одержувач.
    Статус рейсу не змінюється: що робити далі, вирішують диспетчер і сторони (за потреби — спір).
    ДТП і поломка ставлять позначку «Інцидент» (час прибуття не рахується, доки диспетчер не зніме її).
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
        photo=photo or "", created_by=user, client_id=client_id, air_alert=bool(air_alert),
    )
    if kind in TripEvent.URGENT_KINDS:
        _set_incident(trip, event)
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
    if side == "consignee":  # інтеграції: одержувач підписав е-ТТН і акт приймання
        integration_outbox.trip_event(trip, "act.signed")
    return trip


# --- Спори (ОП-3, docs/exception-processes.md розділ 3) ------------------------------------------
# Спір — позначка рейсу, а не статус (рішення 29.12.2026): кроки рейсу ним не блокуються.
# Таймаути (відповідь другої сторони, прийняття рішення оператора) — функції нижче; їх викликає
# фонова задача (trips/tasks.py) або команда `manage.py dispute_deadlines`.

D = Dispute.State
CLAIM_MAX = Decimal("10000000")


def _short(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _user(user):
    return user if getattr(user, "is_authenticated", False) else None


def _money(value: Decimal) -> Decimal:
    return value.quantize(_CENT)


def refresh_dispute_flag(trip_id: int) -> None:
    """Перерахувати позначку рейсу: кількість відкритих спорів і суму вимог (вона й заморожується)."""
    from django.db.models import Count, Sum
    agg = Dispute.objects.filter(trip_id=trip_id, state__in=Dispute.ACTIVE).aggregate(
        n=Count("id"), amount=Sum("claim_amount"))
    Trip.objects.filter(pk=trip_id).update(open_disputes=agg["n"] or 0,
                                           disputed_amount=agg["amount"] or Decimal("0"))


def computed_claim(trip: Trip, reason: str):
    """Сума вимоги з даних рейсу, якщо ініціатор її не вказав (None — порахувати не можна):
    простій — оплата понад норму за умовами замовлення; недостача — вага понад норму убутку ×
    ціна вантажу з замовлення (формула 4.2)."""
    if reason == Dispute.Reason.IDLE:
        amount = idle_time(trip)["amount"]
        return amount if amount else None
    if reason == Dispute.Reason.SHORTAGE:
        # норма убутку й похибка ваг — із замовлення (компенсації, trips/compensation.py)
        from .compensation import shortage_calc
        calc = shortage_calc(trip)
        return calc["amount"] if calc and calc["amount"] else None
    return None


def parse_claim(value):
    """Сума вимоги з форми: «1 900,50» → Decimal; порожньо → None."""
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value).replace(" ", "").replace("\u00a0", "").replace(",", "."))
    except (ArithmeticError, ValueError):
        raise ValidationError("Суму вимоги вкажіть числом, напр. 1900,50.")
    if not amount.is_finite() or amount < 0 or amount > CLAIM_MAX:
        raise ValidationError("Сума вимоги — від 0 до 10 000 000 грн.")
    return _money(amount)


def _attach(dispute: Dispute, files, company, user) -> None:
    from .models import DisputeAttachment
    for f in files or []:
        DisputeAttachment.objects.create(dispute=dispute, file=f, company=company, uploaded_by=_user(user))


def _event(dispute: Dispute, text: str, user=None, at=None) -> TripEvent:
    return TripEvent.objects.create(trip_id=dispute.trip_id, kind=TripEvent.Kind.DISPUTE, at=at or timezone.now(),
                                    note=_short(text), created_by=_user(user))


def _after_close(dispute: Dispute) -> None:
    """Спір закрито: позначка рейсу перераховується; доставлений рейс може завершити замовлення.
    Спір із сумою про недостачу, пошкодження чи простій — акт врегулювання (trips/compensation.py)."""
    refresh_dispute_flag(dispute.trip_id)
    from .compensation import on_dispute_closed
    on_dispute_closed(dispute)
    trip = Trip.objects.get(pk=dispute.trip_id)
    if trip.status == S.DELIVERED:
        complete_order_if_done(trip.order)


@transaction.atomic
def open_dispute(trip: Trip, company, role: str, reason: str, description: str, user=None,
                 claim_amount=None, files=(), late_ok: bool = False) -> Dispute:
    """Учасник рейсу відкриває спір. Рейс не зупиняється — з'являється позначка «спір».
    Друга сторона договору має відповісти за DISPUTE_RESPONSE_DAYS днів. Хто має право (роль у
    рейсі, посада) — перевіряє виклик. Спір про недостачу — не пізніше SHORTAGE_DISPUTE_HOURS після
    приймання (late_ok — лише для демо-даних із минулими датами)."""
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if trip.status not in Dispute.ALLOWED_TRIP_STATUSES:
        raise ValidationError(
            "Спір можна відкрити, коли машина вже на завантаженні: на завантаженні, у дорозі, "
            "на розвантаженні або після доставки."
        )
    if reason not in Dispute.Reason.values:
        raise ValidationError("Оберіть причину спору.")
    until = shortage_dispute_until(trip)
    if reason == Dispute.Reason.SHORTAGE and until is not None and timezone.now() > until and not late_ok:
        local = timezone.localtime(until)
        raise ValidationError(
            f"Спір про недостачу відкривають протягом {shortage_dispute_hours()} год після приймання вантажу — "
            f"строк минув {local:%d.%m.%Y о %H:%M}. Вага на вивантаженні вважається погодженою; інші питання "
            "(пошкодження, документи тощо) можна винести спором з іншої причини."
        )
    if trip.disputes.filter(state__in=Dispute.ACTIVE, reason=reason).exists():
        raise ValidationError(f"За цим рейсом уже відкрито спір з причини «{Dispute.Reason(reason).label}».")
    if role not in Dispute.Role.values:
        raise ValidationError("Невідома роль у рейсі.")
    if trip.allocation.own_fleet and role in (Dispute.Role.CUSTOMER, Dispute.Role.CARRIER):
        # власний транспорт: замовник і перевізник — та сама компанія, спору між ними немає
        raise ValidationError("Свій транспорт: замовник і перевізник — одна компанія, спір між ними не відкривається.")
    description = (description or "").strip()
    if len(description) < 5:
        raise ValidationError("Опишіть, що сталося.")
    amount = claim_amount if claim_amount is None or isinstance(claim_amount, Decimal) else parse_claim(claim_amount)
    computed = False
    if amount is None and reason in Dispute.COMPUTED_REASONS:
        amount = computed_claim(trip, reason)
        computed = amount is not None

    now = timezone.now()
    dispute = Dispute.objects.create(
        trip=trip, opened_by=_user(user), opened_company=company, opened_role=role, reason=reason,
        description=description[:5000], claim_amount=amount, claim_computed=computed,
        response_due_at=now + datetime.timedelta(days=dispute_response_days()),
    )
    _attach(dispute, files, company, user)
    refresh_dispute_flag(trip.pk)
    label = Dispute.Reason(reason).label
    _event(dispute, f"Відкрито спір ({Dispute.Role(role).label.lower()}, {company}): {label}. {description}",
           user, now)
    log(user, "dispute_opened", dispute, f"{label}: {_short(description, 200)}", company=company)
    # компенсації: спір про недостачу чи пошкодження відкрив замовник — одразу претензія перевізнику
    from .compensation import ensure_claim
    ensure_claim(dispute, user)
    return dispute


@transaction.atomic
def respond_dispute(dispute: Dispute, company, agree: bool, text: str = "", user=None, files=()) -> Dispute:
    """Друга сторона договору відповідає: згодна — спір врегульовано сторонами (сума вимоги — сума
    врегулювання); не згодна (з поясненням) — спір іде оператору."""
    dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=dispute.pk)
    if dispute.state != D.OPEN:
        raise ValidationError("Відповісти можна лише на спір, що чекає відповіді.")
    if company.pk != dispute.respondent_company.pk:
        raise ValidationError("Відповідає друга сторона договору: "
                              f"{Dispute.Role(dispute.respondent_role).label.lower()} рейсу.")
    text = (text or "").strip()
    if not agree and len(text) < 5:
        raise ValidationError("Поясніть, чому ви не згодні з вимогою.")
    now = timezone.now()
    dispute.response = Dispute.Response.AGREE if agree else Dispute.Response.DISAGREE
    dispute.response_text, dispute.responded_company = text[:5000], company
    dispute.responded_by, dispute.responded_at = _user(user), now
    fields = ["response", "response_text", "responded_company", "responded_by", "responded_at", "state"]
    if agree:
        dispute.state, dispute.resolved_at, dispute.decision_amount = D.SETTLED, now, dispute.claim_amount
        fields += ["resolved_at", "decision_amount"]
    else:
        dispute.state, dispute.escalated_at, dispute.escalation_reason = D.ESCALATED, now, Dispute.Escalation.DISAGREE
        fields += ["escalated_at", "escalation_reason"]
    dispute.save(update_fields=fields)
    _attach(dispute, files, company, user)
    verdict = "згодна — спір врегульовано сторонами" if agree else "не згодна, спір передано оператору платформи"
    _event(dispute, f"Відповідь у спорі ({company}): {verdict}. {text}", user, now)
    log(user, "dispute_settled" if agree else "dispute_escalated", dispute, _short(text, 200) or verdict,
        company=company)
    notify.dispute_changed(dispute, actor=user)
    if agree:
        _after_close(dispute)
    return dispute


def _escalate(dispute: Dispute, reason: str, user=None, company=None, now=None) -> Dispute:
    now = now or timezone.now()
    dispute.state, dispute.escalated_at, dispute.escalation_reason = D.ESCALATED, now, reason
    dispute.save(update_fields=["state", "escalated_at", "escalation_reason"])
    _event(dispute, f"Спір передано оператору платформи: {Dispute.Escalation(reason).label.lower()}", user, now)
    log(user, "dispute_escalated", dispute, Dispute.Escalation(reason).label,
        company=company or dispute.opened_company)
    notify.dispute_changed(dispute, actor=user)
    return dispute


@transaction.atomic
def escalate_dispute(dispute: Dispute, company, user=None) -> Dispute:
    """Сторона договору (або ініціатор) сама передає спір оператору, не чекаючи строку."""
    dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=dispute.pk)
    if dispute.state != D.OPEN:
        raise ValidationError("Оператору можна передати лише спір, що чекає відповіді.")
    return _escalate(dispute, Dispute.Escalation.MANUAL, user, company)


@transaction.atomic
def take_dispute(dispute: Dispute, user=None) -> Dispute:
    """Оператор узяв спір у розгляд (і той, що ще чекає відповіді сторони)."""
    dispute = Dispute.objects.select_for_update().get(pk=dispute.pk)
    if dispute.state not in (D.OPEN, D.ESCALATED):
        raise ValidationError("У розгляд можна взяти спір, що чекає відповіді або переданий оператору.")
    dispute.state = D.REVIEW
    dispute.escalated_at = dispute.escalated_at or timezone.now()
    dispute.save(update_fields=["state", "escalated_at"])
    _event(dispute, "Оператор платформи взяв спір у розгляд", user)
    log(user, "dispute_review", dispute, company=dispute.opened_company)
    return dispute


@transaction.atomic
def resolve_dispute(dispute: Dispute, resolution: str, user=None, reject: bool = False, amount=None) -> Dispute:
    """Рішення оператора (обов'язковий текст, необов'язкова сума). Рішення рекомендаційне (ПС-9):
    сторони мають DISPUTE_ACCEPTANCE_DAYS днів, щоб заперечити; мовчання — прийнято."""
    dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=dispute.pk)
    if dispute.state not in (D.OPEN, D.ESCALATED, D.REVIEW):
        raise ValidationError("Рішення за цим спором уже ухвалено.")
    resolution = (resolution or "").strip()
    if not resolution:
        raise ValidationError("Напишіть текст рішення.")
    amount = amount if amount is None or isinstance(amount, Decimal) else parse_claim(amount)
    now = timezone.now()
    dispute.state, dispute.resolution, dispute.resolved_by = D.DECIDED, resolution, _user(user)
    dispute.decision_rejects = reject
    dispute.decision_amount = Decimal("0.00") if reject else amount
    dispute.decided_at = now
    dispute.acceptance_due_at = now + datetime.timedelta(days=dispute_acceptance_days())
    dispute.escalated_at = dispute.escalated_at or now
    dispute.save(update_fields=["state", "resolution", "resolved_by", "decision_rejects", "decision_amount",
                                "decided_at", "acceptance_due_at", "escalated_at"])
    verdict = "вимогу відхилено" if reject else "вимогу задоволено"
    _event(dispute, f"Рішення оператора ({verdict}; рекомендаційне, заперечити — до "
                    f"{timezone.localtime(dispute.acceptance_due_at):%d.%m.%Y}): {resolution}", user, now)
    log(user, "dispute_rejected" if reject else "dispute_resolved", dispute, _short(resolution, 200),
        company=dispute.opened_company)
    notify.dispute_decided(dispute)
    return dispute


def _finalize(dispute: Dispute, note: str, user=None, now=None) -> Dispute:
    now = now or timezone.now()
    dispute.state = D.REJECTED if dispute.decision_rejects else D.RESOLVED
    dispute.resolved_at = now
    dispute.save(update_fields=["state", "resolved_at"])
    _event(dispute, note, user, now)
    log(user, "dispute_closed", dispute, note, company=dispute.opened_company)
    notify.dispute_changed(dispute, actor=user)
    _after_close(dispute)
    return dispute


def _contract_side(dispute: Dispute, company) -> str:
    trip = dispute.trip
    if company.pk == trip.order.customer_id:
        return Dispute.Role.CUSTOMER
    if company.pk == trip.allocation.carrier_id:
        return Dispute.Role.CARRIER
    raise ValidationError("Рішення оператора приймають або заперечують сторони договору: замовник і перевізник.")


@transaction.atomic
def accept_decision(dispute: Dispute, company, user=None) -> Dispute:
    """Сторона договору приймає рішення оператора. Прийняли обидві — спір закрито одразу."""
    dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=dispute.pk)
    if dispute.state != D.DECIDED:
        raise ValidationError("Немає рішення оператора, яке чекає прийняття.")
    side = _contract_side(dispute, company)
    field = "customer_accepted_at" if side == Dispute.Role.CUSTOMER else "carrier_accepted_at"
    if getattr(dispute, field):
        raise ValidationError("Ви вже прийняли це рішення.")
    now = timezone.now()
    setattr(dispute, field, now)
    dispute.save(update_fields=[field])
    _event(dispute, f"Рішення оператора прийняв {Dispute.Role(side).label.lower()} ({company})", user, now)
    if dispute.customer_accepted_at and dispute.carrier_accepted_at:
        _finalize(dispute, "Рішення оператора прийнято обома сторонами. Спір закрито.", user, now)
    return dispute


@transaction.atomic
def object_decision(dispute: Dispute, company, text: str, user=None) -> Dispute:
    """Сторона договору заперечує рішення оператора (з поясненням). Рішення рекомендаційне: спір на
    платформі закривається з позначкою «не прийнято», далі сторони — самостійно або в суді."""
    dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=dispute.pk)
    if dispute.state != D.DECIDED:
        raise ValidationError("Немає рішення оператора, яке чекає прийняття.")
    side = _contract_side(dispute, company)
    text = (text or "").strip()
    if len(text) < 5:
        raise ValidationError("Поясніть, чому ви не приймаєте рішення.")
    now = timezone.now()
    dispute.state, dispute.objection_text, dispute.objected_company = D.OBJECTED, text[:5000], company
    dispute.objected_at = dispute.resolved_at = now
    dispute.save(update_fields=["state", "objection_text", "objected_company", "objected_at", "resolved_at"])
    _event(dispute, f"Рішення оператора не прийняв {Dispute.Role(side).label.lower()} ({company}): {text}", user, now)
    log(user, "dispute_objected", dispute, _short(text, 200), company=company)
    notify.dispute_changed(dispute, actor=user)
    _after_close(dispute)
    return dispute


# --- Строки спорів (для фонової задачі й команди dispute_deadlines) ---

def escalate_overdue_disputes(now=None) -> int:
    """Друга сторона не відповіла за DISPUTE_RESPONSE_DAYS днів — спір іде оператору."""
    now = now or timezone.now()
    done = 0
    for pk in Dispute.objects.filter(state=D.OPEN, response_due_at__lte=now).values_list("pk", flat=True):
        with transaction.atomic():
            dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=pk)
            if dispute.state != D.OPEN:  # поки чекали, сторона встигла відповісти
                continue
            _escalate(dispute, Dispute.Escalation.NO_RESPONSE, now=now)
            done += 1
    return done


def accept_overdue_decisions(now=None) -> int:
    """Сторона не заперечила рішення оператора за DISPUTE_ACCEPTANCE_DAYS днів — рішення прийнято."""
    now = now or timezone.now()
    done = 0
    for pk in Dispute.objects.filter(state=D.DECIDED, acceptance_due_at__lte=now).values_list("pk", flat=True):
        with transaction.atomic():
            dispute = Dispute.objects.select_for_update().select_related("trip").get(pk=pk)
            if dispute.state != D.DECIDED:
                continue
            _finalize(dispute, f"За {dispute_acceptance_days()} дн. сторони не заперечили рішення оператора — "
                               "рішення вважається прийнятим. Спір закрито.", now=now)
            done += 1
    return done


def run_dispute_deadlines(now=None) -> dict:
    """Усі перевірки строків спорів разом (повторний запуск безпечний)."""
    return {"escalated": escalate_overdue_disputes(now), "accepted": accept_overdue_decisions(now)}


# --- Інцидент: ДТП чи поломка (docs/exception-processes.md 6.1) ---------------------------------

def _set_incident(trip: Trip, event: TripEvent) -> None:
    """Позначка «Інцидент»: час прибуття не рахується, доки диспетчер не зніме її. Повторне ДТП чи
    поломка під час уже позначеного інциденту час початку не зсуває."""
    if trip.incident_since is not None:
        return
    trip.incident_since = event.at
    trip.incident_note = _short(f"{event.get_kind_display().lstrip('⚠ ')}: {event.note}")
    trip.save(update_fields=["incident_since", "incident_note"])


@transaction.atomic
def clear_incident(trip: Trip, user=None, note: str = "", eta=None) -> Trip:
    """Диспетчер перевізника знімає позначку «Інцидент»: рейс продовжується. Новий час прибуття —
    вказаний диспетчером, інакше попередній, зсунутий на тривалість інциденту."""
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if trip.incident_since is None:
        raise ValidationError("У рейсі немає позначки «Інцидент».")
    now = timezone.now()
    if eta is not None:
        if eta < now:
            raise ValidationError("Новий час прибуття не може бути в минулому.")
        trip.eta_unloading_at = eta
    elif trip.eta_unloading_at:
        trip.eta_unloading_at += max(now - trip.incident_since, datetime.timedelta(0))
    minutes = int((now - trip.incident_since).total_seconds() // 60)
    trip.incident_since, trip.incident_note = None, ""
    trip.save(update_fields=["incident_since", "incident_note", "eta_unloading_at"])
    note = (note or "").strip()
    text = f"Інцидент знято, рейс продовжується (тривав {minutes // 60} год {minutes % 60} хв)"
    if note:
        text += f": {note}"
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=now, note=_short(text), created_by=_user(user))
    log(user, "trip_incident_cleared", trip, _short(text), company=trip.allocation.carrier)
    return trip


# --- Повідомлення складів: невідповідна машина, затримка відвантаження, відмова в прийманні (хвиля Д-1) ---

SR = SiteReport.Kind

# вид: (хто може, у яких статусах рейсу; текст помилки)
SITE_REPORT_RULES = {
    (SR.MISMATCH, SiteReport.Role.SHIPPER): (
        {S.PLANNED, S.LOADING}, "Про невідповідну машину на завантаженні можна повідомити до «Завантажено»."),
    (SR.MISMATCH, SiteReport.Role.CONSIGNEE): (
        {S.IN_TRANSIT, S.UNLOADING}, "Про невідповідну машину на вивантаженні можна повідомити до приймання."),
    (SR.LOADING_DELAY, SiteReport.Role.SHIPPER): (
        {S.PLANNED, S.LOADING}, "Затримку відвантаження можна зафіксувати лише до «Завантажено»."),
    (SR.REFUSAL, SiteReport.Role.CONSIGNEE): (
        {S.UNLOADING}, "Відмовити в прийманні можна, коли машина прибула на вивантаження."),
}


@transaction.atomic
def create_site_report(trip: Trip, kind: str, role: str, company, reason: str, note: str = "", photo=None,
                       ready_at=None, user=None, at=None) -> SiteReport:
    """Склад повідомляє про машину на своїй точці. Хто має право (роль у рейсі) — перевіряє виклик;
    тут — бізнес-правила: статус рейсу, причина, фото, час готовності. Статус рейсу не змінюється."""
    at = at or timezone.now()
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    rule = SITE_REPORT_RULES.get((kind, role))
    if rule is None:
        raise ValidationError("Ця дія доступна іншій стороні рейсу.")
    statuses, wrong_status = rule
    if trip.status not in statuses:
        raise ValidationError(wrong_status)
    if reason not in SiteReport.REASONS[kind]:
        raise ValidationError("Оберіть причину.")
    note = (note or "").strip()[:2000]
    if reason == SiteReport.Reason.OTHER and len(note) < 5:
        raise ValidationError("Опишіть, що сталося.")
    if kind in (SR.MISMATCH, SR.REFUSAL) and not photo:
        raise ValidationError("Додайте фото: воно потрібне як доказ для перевізника, замовника й оператора.")
    if kind == SR.LOADING_DELAY:
        if ready_at is None:
            raise ValidationError("Вкажіть, коли вантаж буде готовий.")
        if ready_at <= at:
            raise ValidationError("Час готовності має бути пізніше, ніж зараз.")
    report = SiteReport.objects.create(
        trip=trip, kind=kind, role=role, company=company, reason=reason, note=note, photo=photo or "",
        ready_at=ready_at if kind == SR.LOADING_DELAY else None,
        created_by=user if getattr(user, "is_authenticated", False) else None, created_at=at,
    )
    reason_label = SiteReport.Reason(reason).label.lower()
    # Затримка й відмова — факти перебігу рейсу (простій, рішення сторін): пишемо в журнал.
    # Скаргу на невідповідну машину в журнал не пишемо — її бачать лише перевізник (без автора),
    # замовник, автор і оператор.
    if kind == SR.LOADING_DELAY:
        ready = timezone.localtime(ready_at).strftime("%d.%m %H:%M")
        TripEvent.objects.create(
            trip=trip, kind=TripEvent.Kind.LOADING_ISSUE, at=at, created_by=report.created_by,
            note=_short(f"Затримка відвантаження з вини відправника: {reason_label}, готовність — {ready}. {note}"),
        )
    elif kind == SR.REFUSAL:
        TripEvent.objects.create(
            trip=trip, kind=TripEvent.Kind.UNLOADING_ISSUE, at=at, created_by=report.created_by,
            note=_short(f"Одержувач відмовив у прийманні: {reason_label}. {note} Рейс не скасовано: рішення — "
                        "за замовником і перевізником."),
        )
    log(user, "site_report", trip, _short(f"{report.get_kind_display()}: {reason_label}. {note}", 300),
        company=company)
    return report


def loading_delay_since(trip: Trip):
    """Від коли простій на завантаженні — з вини відправника (перша зафіксована затримка відвантаження)."""
    first = trip.site_reports.filter(kind=SR.LOADING_DELAY).order_by("created_at").first()
    return first.created_at if first else None
