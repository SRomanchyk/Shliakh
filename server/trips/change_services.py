"""Запити на зміну рейсу: подати, погодити, відхилити, відкликати, протермінувати (ПС-21, ПС-22).

Правила (docs/exception-processes.md, розділи 0.2, 5, 6.5):
- Заміну машини (тягача, причепа) чи водія подає перевізник (керівник, логіст, диспетчер) — до
  завантаження й у дорозі, без перевантаження вантажу (причіп після завантаження не змінюється).
  Нова техніка й водій — лише зі свого автопарку з чинною прив'язкою (субпідряд заборонено).
  Замовник погоджує лише тоді, коли тип кузова не той, що в замовленні; інакше заміна діє одразу,
  а замовник, відправник, одержувач і колеги перевізника дізнаються зі сповіщення.
- Скасування рейсу замовником — до завантаження, з причиною. Перевізник підтверджує або відхиляє
  протягом строку; не відповів — скасування діє (замовника не можна змусити вантажити).
  Менш ніж за 12 год до початку завантаження — компенсація холостої подачі (% фрахту з замовлення);
  гроші поки лише показуються, резерв не рухається.
- Після завантаження ТТН не переписується: зміна — відмітка до ТТН (after_loading).

Перевірку «хто діє» (посада, сторона рейсу) робить шар API (`api/change_views.py`); тут — правила рейсу.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import log
from notifications import events as notify
from orders.models import Order

from .models import Trip, TripChangeRequest, TripEvent

R = TripChangeRequest
S = Trip.Status

# Коли можна подати запит кожного виду
CREW_STATUSES = [S.PLANNED, S.LOADING, S.IN_TRANSIT]
CANCEL_STATUSES = [S.PLANNED, S.LOADING]

# Строк відповіді (розділ 5.5: згода замовника на зміну кузова — 2 год; 6.5: підтвердження скасування)
ANSWER_HOURS = {R.Kind.CREW: 2, R.Kind.CANCEL: 2}
# Переадресація й переїзд: 30 хв у дорозі, 2 год до виїзду із завантаження — redirect_services.answer_window

# Початок завантаження: точного вікна в замовленні поки немає — вважаємо 08:00 дня рейсу (за Києвом)
LOADING_DAY_START = datetime.time(8, 0)


def _plate(x) -> str:
    return x.plate if x else ""


def _name(d) -> str:
    return d.full_name if d else ""


def _last_position(trip: Trip):
    from tracking.services import last_position  # трекінг — модуль поверх рейсів

    return last_position(trip)


def loading_start(trip: Trip) -> datetime.datetime:
    return timezone.make_aware(datetime.datetime.combine(trip.date, LOADING_DAY_START))


def trip_freight(trip: Trip) -> Decimal:
    """Фрахт рейсу за договором (план): ставка × план, т — або ставка за рейс."""
    a = trip.allocation
    if a.order.rate_unit == Order.RateUnit.PER_T:
        return (a.rate * (trip.planned_t or Decimal(0))).quantize(Decimal("0.01"))
    return a.rate.quantize(Decimal("0.01"))


def cancel_compensation(trip: Trip, now=None) -> dict:
    """Компенсація холостої подачі при скасуванні замовником зараз: чи належить і скільки.
    Належить, якщо в замовленні задано відсоток і до початку завантаження менш ніж 12 год
    (або машина вже на завантаженні)."""
    now = now or timezone.now()
    order = trip.order
    percent = order.idle_run_percent
    start = loading_start(trip)
    hours_left = (start - now).total_seconds() / 3600
    late = trip.arrived_loading_at is not None or hours_left < Order.CANCEL_NOTICE_HOURS
    due = percent is not None and percent > 0 and late
    amount = (trip_freight(trip) * percent / 100).quantize(Decimal("0.01")) if due else None
    return {"percent": percent, "due": due, "amount": amount, "loading_start": start,
            "notice_hours": Order.CANCEL_NOTICE_HOURS}


# --- Заміна машини чи водія ---------------------------------------------------------------

def _check_crew(trip: Trip, tractor, trailer, driver, day: datetime.date) -> list[str]:
    """Ті самі перевірки, що й при створенні рейсу (Trip.clean), але на день заміни."""
    carrier_id = trip.allocation.carrier_id
    errors = []
    if tractor.carrier_id != carrier_id or not tractor.is_active:
        errors.append("Тягач має бути з вашого автопарку й у роботі: субпідрядники заборонені.")
    if trailer is None:
        errors.append(f"На {day:%d.%m.%Y} до тягача {tractor.plate} не зчеплено причіп.")
    else:
        if trailer.carrier_id != carrier_id or not trailer.is_active:
            errors.append("Причіп має бути з вашого автопарку й у роботі.")
        if trip.planned_t and trailer.capacity_t < trip.planned_t:
            errors.append(f"Вантажопідйомність причепа {trailer.plate} менша за план рейсу.")
        if tractor.trailer_on(day) != trailer:
            errors.append(f"Причіп {trailer.plate} не зчеплений з тягачем {tractor.plate} на {day:%d.%m.%Y}. "
                          "Спершу оформіть зчеплення в «Автопарку».")
    if driver is None:
        errors.append(f"На {day:%d.%m.%Y} до тягача {tractor.plate} не прив'язано водія.")
    else:
        if driver.carrier_id != carrier_id or not driver.is_active:
            errors.append("Водій має працювати у вашій компанії.")
        if tractor.driver_on(day) != driver:
            errors.append(f"Водій {driver} не прив'язаний до тягача {tractor.plate} на {day:%d.%m.%Y}. "
                          "Спершу оформіть прив'язку в «Автопарку».")
        if driver.license_valid_to < day:
            errors.append(f"Посвідчення водія {driver} прострочене.")
    # Інший тип кузова, ніж у замовленні, тут не помилка: заміну тоді погоджує замовник
    return errors


def crew_day(trip: Trip, now=None) -> datetime.date:
    """День, на який перевіряються прив'язки: дата рейсу, а якщо вона минула — сьогодні."""
    today = timezone.localdate(now)
    return max(trip.date, today)


def _crew_changes(trip: Trip, tractor, trailer, driver) -> list[dict]:
    rows = []
    if tractor != trip.tractor:
        rows.append({"field": "tractor", "label": "Тягач",
                     "old": f"{trip.tractor.make_model}, {trip.tractor.plate}",
                     "new": f"{tractor.make_model}, {tractor.plate}"})
    if trailer != trip.trailer:
        old = trip.trailer
        rows.append({"field": "trailer", "label": "Причіп",
                     "old": f"{old.make_model}, {old.get_body_display().lower()}, {old.plate}" if old else "",
                     "new": f"{trailer.make_model}, {trailer.get_body_display().lower()}, {trailer.plate}"})
    if driver != trip.driver:
        old = trip.driver
        rows.append({"field": "driver", "label": "Водій",
                     "old": f"{old.full_name}, посвідчення {old.license_number}" if old else "",
                     "new": f"{driver.full_name}, посвідчення {driver.license_number}"})
    return rows


def _base(trip: Trip, kind: str, company, side: str, reason: str, user, now) -> TripChangeRequest:
    reason = " ".join(str(reason or "").split())
    if len(reason) < 3:
        raise ValidationError("Вкажіть причину зміни.")
    if trip.change_requests.filter(kind=kind, state=R.State.PENDING).exists():
        raise ValidationError("Такий запит за цим рейсом уже чекає відповіді.")
    req = R(trip=trip, kind=kind, requested_by=user, requested_company=company, requested_side=side,
            reason=reason[:500], trip_status=trip.status, after_loading=trip.ttn_data is not None)
    pos = _last_position(trip) if trip.status in Trip.ACTIVE else None
    if pos is not None:
        req.lat, req.lng = pos.lat, pos.lng
    return req


@transaction.atomic
def request_crew_change(trip: Trip, company, reason: str, tractor, trailer=None, driver=None, user=None,
                        now=None) -> TripChangeRequest:
    """Перевізник замінює тягач, причіп і/або водія. Порожні причіп і водій — з прив'язок тягача."""
    now = now or timezone.now()
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if trip.status not in CREW_STATUSES:
        raise ValidationError("Замінити машину чи водія можна до завантаження й у дорозі "
                              f"(зараз рейс «{trip.get_status_display()}»).")
    day = crew_day(trip, now)
    trailer = trailer or tractor.trailer_on(day)
    driver = driver or tractor.driver_on(day)
    errors = _check_crew(trip, tractor, trailer, driver, day)
    if errors:
        raise ValidationError(errors)
    if trip.ttn_data is not None and trailer != trip.trailer:
        raise ValidationError("Вантаж уже в причепі: після завантаження можна замінити лише тягач і водія. "
                              "Перевантаження в іншу зчіпку — окремий процес (наступна хвиля).")
    changes = _crew_changes(trip, tractor, trailer, driver)
    if not changes:
        raise ValidationError("Нічого не змінюється: це той самий екіпаж.")
    req = _base(trip, R.Kind.CREW, company, R.Side.CARRIER, reason, user, now)
    req.changes = changes
    req.old_tractor, req.new_tractor = trip.tractor, tractor
    req.old_trailer, req.new_trailer = trip.trailer, trailer
    req.old_driver, req.new_driver = trip.driver, driver
    # Інший тип кузова, ніж у замовленні (договорі), — лише за згодою замовника
    if trailer.body != trip.order.body:
        req.approver_side = R.Side.CUSTOMER
        req.deadline = now + datetime.timedelta(hours=ANSWER_HOURS[R.Kind.CREW])
        req.save()
        log(user, "trip_change_requested", req, f"{req.get_kind_display()}: {req.summary()}"[:300], company=company)
        notify.change_requested(req, actor=user)
        return req
    req.approver_side = R.Side.NONE
    req.state = R.State.APPROVED
    req.decided_at = now
    req.save()
    log(user, "trip_change_requested", req, f"{req.get_kind_display()}: {req.summary()}"[:300], company=company)
    _apply(req, trip, user, now)
    return req


def _apply_crew(req: TripChangeRequest, trip: Trip, user, now) -> None:
    if trip.status not in CREW_STATUSES:
        raise ValidationError(f"Рейс уже «{trip.get_status_display()}»: заміну виконати не можна.")
    day = crew_day(trip, now)
    errors = _check_crew(trip, req.new_tractor, req.new_trailer, req.new_driver, day)
    if errors:
        raise ValidationError(errors)
    if trip.ttn_data is not None and req.new_trailer != trip.trailer:
        raise ValidationError("Вантаж уже в причепі: замінити причіп після завантаження не можна.")
    trip.tractor, trip.trailer, trip.driver = req.new_tractor, req.new_trailer, req.new_driver
    trip.save(update_fields=["tractor", "trailer", "driver"])
    req.after_loading = trip.ttn_data is not None
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=now, created_by=user,
                             note=f"Заміна екіпажу: {req.summary()}. Причина: {req.reason}"[:300],
                             lat=req.lat, lng=req.lng)


def _apply_cancel(req: TripChangeRequest, trip: Trip, user, now) -> None:
    if trip.status not in CANCEL_STATUSES:
        raise ValidationError(f"Рейс уже «{trip.get_status_display()}»: скасувати його не можна.")
    trip.status = S.CANCELLED
    trip.save(update_fields=["status"])
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.STATUS, status=S.CANCELLED, at=now, created_by=user,
                             note=f"Скасовано замовником. Причина: {req.reason}"[:300])
    # Інші запити за скасованим рейсом втрачають сенс
    trip.change_requests.filter(state=R.State.PENDING).exclude(pk=req.pk).update(
        state=R.State.WITHDRAWN, decided_at=now, decision_note="Рейс скасовано")


def _apply(req: TripChangeRequest, trip: Trip, user, now) -> None:
    if req.kind == R.Kind.CREW:
        _apply_crew(req, trip, user, now)
    elif req.kind == R.Kind.CANCEL:
        _apply_cancel(req, trip, user, now)
    elif req.kind in R.ROUTE_KINDS:  # переадресація й переїзд (задача 2.6)
        from .redirect_services import apply_route

        apply_route(req, trip, user, now)
    else:
        raise ValidationError("Цей вид зміни ще не підтримується.")
    req.applied_at = now
    req.save()
    log(user, "trip_change_applied", req, f"{req.get_kind_display()} в рейсі {trip.ttn_number}: "
        f"{req.summary() or req.reason}"[:300], company=req.requested_company)
    notify.change_applied(req, actor=user)
    if req.kind in R.ROUTE_KINDS:
        # коригування рахунків (хвиля 6): доплату погоджено вже після рахунку — коригування до рахунку на фрахт
        from billing.corrections import after_route_change

        after_route_change(req, user)
    if req.kind == R.Kind.CANCEL:
        from .services import complete_order_if_done  # останній рейс скасовано, обсяг доставлено

        complete_order_if_done(trip.order)


# --- Скасування рейсу замовником ----------------------------------------------------------

@transaction.atomic
def request_cancel(trip: Trip, company, reason: str, user=None, now=None) -> TripChangeRequest:
    """Замовник просить скасувати рейс до завантаження. Перевізник підтверджує протягом строку."""
    now = now or timezone.now()
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if trip.status not in CANCEL_STATUSES:
        raise ValidationError("Скасувати рейс можна лише до завантаження; після — переадресація або повернення "
                              "вантажу (наступна хвиля) чи спір.")
    req = _base(trip, R.Kind.CANCEL, company, R.Side.CUSTOMER, reason, user, now)
    comp = cancel_compensation(trip, now)
    req.compensation_percent = comp["percent"] if comp["due"] else None  # заповнено — компенсація належить
    req.compensation_amount = comp["amount"]
    req.changes = [{"field": "status", "label": "Статус рейсу", "old": trip.get_status_display(),
                    "new": S.CANCELLED.label}]
    req.approver_side = R.Side.CARRIER
    req.deadline = now + datetime.timedelta(hours=ANSWER_HOURS[R.Kind.CANCEL])
    req.save()
    log(user, "trip_change_requested", req, f"{req.get_kind_display()}: {req.reason}"[:300], company=company)
    notify.change_requested(req, actor=user)
    return req


# --- Відповідь на запит -------------------------------------------------------------------

def _pending(req: TripChangeRequest) -> TripChangeRequest:
    req = R.objects.select_for_update().select_related("trip").get(pk=req.pk)
    if req.state != R.State.PENDING:
        raise ValidationError(f"Запит уже «{req.get_state_display().lower()}».")
    return req


@transaction.atomic
def approve(req: TripChangeRequest, user=None, note: str = "", now=None) -> TripChangeRequest:
    now = now or timezone.now()
    req = _pending(req)  # протерміновані запити шар API закриває до відповіді (expire_overdue)
    trip = Trip.objects.select_for_update().get(pk=req.trip_id)
    req.state, req.decided_by, req.decided_at = R.State.APPROVED, user, now
    req.decision_note = " ".join(str(note or "").split())[:500]
    _apply(req, trip, user, now)
    return req


@transaction.atomic
def reject(req: TripChangeRequest, user=None, note: str = "", now=None) -> TripChangeRequest:
    now = now or timezone.now()
    req = _pending(req)
    note = " ".join(str(note or "").split())
    if len(note) < 3:
        raise ValidationError("Вкажіть, чому відхиляєте.")
    req.state, req.decided_by, req.decided_at, req.decision_note = R.State.REJECTED, user, now, note[:500]
    req.save()
    log(user, "trip_change_rejected", req, note[:300])
    notify.change_decided(req, actor=user)
    return req


@transaction.atomic
def withdraw(req: TripChangeRequest, user=None, now=None) -> TripChangeRequest:
    """Автор відкликає свій запит, доки на нього не відповіли."""
    now = now or timezone.now()
    req = _pending(req)
    req.state, req.decided_by, req.decided_at = R.State.WITHDRAWN, user, now
    req.decision_note = "Відкликано автором"
    req.save()
    log(user, "trip_change_withdrawn", req, req.get_kind_display(), company=req.requested_company)
    notify.change_decided(req, actor=user)
    return req


def expire(req: TripChangeRequest, now=None) -> TripChangeRequest:
    """Строк відповіді минув. Скасування замовником набуває чинності (замовника не можна змусити
    вантажити); заміна з іншим кузовом без згоди замовника — протермінована, екіпаж лишається."""
    now = now or timezone.now()
    trip = Trip.objects.select_for_update().get(pk=req.trip_id)
    if req.kind == R.Kind.CANCEL and trip.status in CANCEL_STATUSES:
        req.state, req.decided_at = R.State.APPROVED, now
        req.decision_note = "Перевізник не відповів у строк — скасування набуло чинності"
        _apply(req, trip, None, now)
        return req
    req.state, req.decided_at = R.State.EXPIRED, now
    req.decision_note = "Строк відповіді минув"
    req.save()
    log(None, "trip_change_expired", req, req.get_kind_display(), company=req.requested_company)
    notify.change_decided(req)
    return req


def expire_overdue(trip: Trip | None = None, now=None) -> int:
    """Протермінувати всі запити, строк відповіді яких минув. Викликається «ліниво» при відкритті
    запитів рейсу і фоновою задачею (trips/tasks_changes.py). Повертає кількість оброблених."""
    now = now or timezone.now()
    qs = R.objects.filter(state=R.State.PENDING, deadline__lt=now)
    if trip is not None:
        qs = qs.filter(trip=trip)
    done = 0
    for pk in qs.values_list("pk", flat=True):
        with transaction.atomic():
            req = R.objects.select_for_update().filter(pk=pk, state=R.State.PENDING).first()
            if req is None:
                continue
            try:
                expire(req, now)
            except ValidationError:
                # Рейс уже не можна змінити (напр. завантажено) — запит просто протерміновано
                req.state, req.decided_at, req.decision_note = R.State.EXPIRED, now, "Строк відповіді минув"
                req.save()
            done += 1
    return done


def withdraw_pending(trip: Trip, note: str, now=None) -> int:
    """Рейс скасовано іншим шляхом (перевізником) — запити, що чекають, більше не потрібні."""
    now = now or timezone.now()
    return trip.change_requests.filter(state=R.State.PENDING).update(
        state=R.State.WITHDRAWN, decided_at=now, decision_note=note[:500])


def crew_history(trip: Trip) -> list[TripChangeRequest]:
    """Історія екіпажів рейсу: виконані заміни, від першої."""
    return list(trip.change_requests.filter(kind=R.Kind.CREW, applied_at__isnull=False).order_by("applied_at"))
