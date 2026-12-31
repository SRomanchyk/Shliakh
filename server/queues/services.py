"""Черга й слоти на точках: правила (docs/exception-processes.md, 1.3–1.7).

Тут лише правила й зміна станів; сповіщення — queues/alerts.py, викликає їх шар API й таймери ПІСЛЯ дії.

Головне:
- Два потоки черги: у точки окремі «Приймання» (бік рейсу «вивантаження») і «Відвантаження» (бік
  «завантаження») — queues.PointQueueSettings. Усе нижче рахується в межах свого потоку (side).
- Слоти — годинні вікна в межах графіка потоку (не задано — графік точки; і його немає — цілодобово).
  У вікні стільки місць, скільки машин потік пропускає за годину.
- Слот завантаження бронює перевізник при призначенні рейсу (лише на дату рейсу); у точці з обов'язковим
  записом рейс без слоту не призначається. Слот вивантаження система пропонує сама після «Завантажено»
  (найближчий вільний після ETA), диспетчер підтверджує одним натиском або обирає інший.
- «Я на місці» (arrive_loading / arrive_unloading) реєструє машину в черзі. Черговість — за часом прибуття;
  хто приїхав раніше свого слоту, стоїть так, ніби приїхав на початок слоту.
- Запізнився понад допуск чи приїхав без запису в потік з обов'язковим записом — жива черга; простій — від
  виклику на заїзд (таблиця 1.5, Visit.idle_from_call).
- Таймери (нагадування, «не з'явився», простій почався) — run_timers(): Celery-задача queues.tasks і
  команда `manage.py queue_timers`.
"""

import datetime
import json
import math

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from points.models import DAYS, Point, distance_m
from trips.models import Trip, TripEvent

from .models import PointQueueSettings, Visit

V = Visit.State
SIDE = Visit.Side
S = Trip.Status
SLOTS = Point.QueueMode.SLOTS
NO_QUEUE = Point.QueueMode.NONE
HOUR = datetime.timedelta(hours=1)
MIN = datetime.timedelta(minutes=1)

# Строки (docs/exception-processes.md, 1.7). Перевизначаються в config/settings.py.
REMIND_BEFORE = datetime.timedelta(hours=2)    # нагадування водію й диспетчеру до слоту
SKIP_AFTER = datetime.timedelta(minutes=15)    # викликаний не заїхав — точка може пропустити його
POINT_MOVE_LATE = datetime.timedelta(hours=12)  # точка перенесла слот пізніше — простій від первинного
POSITION_FRESH = datetime.timedelta(minutes=15)  # GPS-точка водія, що підходить для перевірки відстані


def far_limit_m() -> int:
    """Далі за стільки метрів від точки «Я на місці» приймається з позначкою «далеко від точки» (розрив 12)."""
    return int(getattr(settings, "QUEUE_FAR_FROM_POINT_M", 2000))


def default_throughput() -> int:
    return int(getattr(settings, "QUEUE_DEFAULT_THROUGHPUT", 4))


# --- Потоки черги точки (два потоки черги) --------------------------------------------------------------
# side — бік рейсу (Visit.Side): "loading" → потік «Відвантаження», "unloading" → потік «Приймання».

FLOW_TITLES = {SIDE.LOADING: "Відвантаження", SIDE.UNLOADING: "Приймання"}
FLOW_HINTS = {SIDE.LOADING: "машини під завантаження", SIDE.UNLOADING: "машини на вивантаження"}


def flow_enabled(point: Point, side: str) -> bool:
    """Чи є в точці цей потік — за призначенням точки (порт лише приймає, тік лише відвантажує)."""
    return point.for_loading if side == SIDE.LOADING else point.for_unloading


def enabled_sides(point: Point) -> list[str]:
    return [s for s in (SIDE.UNLOADING, SIDE.LOADING) if flow_enabled(point, s)]


def flows_of(point: Point) -> dict[str, PointQueueSettings]:
    """Обидва потоки точки (без запису — типові: без черги, допуск 30 хв). Один запит на точку;
    prefetch_related("queue_flows") використовується, якщо є."""
    cached = getattr(point, "_queue_flows", None)
    if cached is not None:
        return cached
    prefetched = getattr(point, "_prefetched_objects_cache", {}).get("queue_flows")
    rows = list(prefetched) if prefetched is not None else (
        list(PointQueueSettings.objects.filter(point=point)) if point.pk else [])
    result = {f.side: f for f in rows}
    for side in (SIDE.LOADING, SIDE.UNLOADING):
        if side not in result:
            result[side] = PointQueueSettings(point=point, side=side)
        result[side].point = point  # той самий об'єкт точки — без зайвих запитів
    point._queue_flows = result
    return result


def flow(point: Point, side: str) -> PointQueueSettings:
    return flows_of(point)[side]


def point_settings(point: Point, side: str) -> PointQueueSettings:
    """Сумісна назва: налаштування потоку черги точки."""
    return flow(point, side)


def throughput(point: Point, side: str) -> int:
    return flow(point, side).throughput_per_hour or default_throughput()


def tolerance(point: Point, side: str) -> datetime.timedelta:
    return datetime.timedelta(minutes=flow(point, side).late_tolerance_min)


def is_slots(point: Point, side: str) -> bool:
    return flow(point, side).queue_mode == SLOTS


def flow_brief(point: Point, side: str) -> dict:
    """Коротко про потік для екранів рейсу й водія: режим, обов'язковість, години."""
    f = flow(point, side)
    return {"id": point.id, "name": point.name, "side": side, "flow": FLOW_TITLES[side],
            "mode": f.queue_mode, "mode_display": f.get_queue_mode_display(), "required": f.queue_required,
            "hours": f.hours, "throughput_per_hour": throughput(point, side)}


def flow_public(point: Point, side: str) -> dict:
    """Потік для картки точки (довідник): бачать усі; зупинку — щоб перевізник знав про неї наперед."""
    f = flow(point, side)
    return {"side": side, "title": FLOW_TITLES[side], "hint": FLOW_HINTS[side], "enabled": flow_enabled(point, side),
            "schedule": f.schedule, "own_schedule": bool(f.schedule), "hours": f.hours,
            "throughput_per_hour": f.throughput_per_hour, "queue_mode": f.queue_mode,
            "queue_mode_display": f.get_queue_mode_display(), "queue_required": f.queue_required,
            "late_tolerance_min": f.late_tolerance_min, "paused": f.is_paused, "pause_reason": f.pause_reason}


FLOW_FIELDS = ("schedule", "throughput_per_hour", "queue_mode", "queue_required", "late_tolerance_min")


def flow_values(data) -> dict:
    """Значення потоку з форми: порожні рядки → None/{}; галочки — як "true"/"1"/True."""
    result = {}
    for name in FLOW_FIELDS:
        if name not in data:
            continue
        v = data[name]
        if name == "schedule":
            if isinstance(v, str):
                try:
                    v = json.loads(v) if v.strip() else {}
                except ValueError:
                    raise ValidationError({"schedule": "Графік не прочитано. Заповніть дні тижня ще раз."}) from None
            v = v or {}
        elif name == "queue_required":
            v = v is True or str(v).lower() in ("1", "true", "yes", "on", "так")
        elif name in ("throughput_per_hour", "late_tolerance_min"):
            v = None if v in (None, "") else v
            if v is not None:
                try:
                    v = int(str(v).strip())
                except ValueError:
                    raise ValidationError({name: "Введіть ціле число."}) from None
            elif name == "late_tolerance_min":
                v = PointQueueSettings._meta.get_field(name).default
        result[name] = v
    return result


def prepare_flows(point: Point, flows: dict) -> tuple[list[str], list[PointQueueSettings]]:
    """Перевірити налаштування потоків з картки точки: {"loading": {...}, "unloading": {...}}.
    Нічого не зберігає (нова точка ще без id). Помилки — ValidationError з ключами "flows.<side>.<поле>".
    Повертає (що змінилося — для журналу, потоки до збереження) → commit_flows після point.save()."""
    errors, changed, to_save = {}, [], []
    point.__dict__.pop("_queue_flows", None)
    current = flows_of(point)
    for side, data in (flows or {}).items():
        if side not in (SIDE.LOADING, SIDE.UNLOADING) or not isinstance(data, dict):
            continue
        f = current[side]
        try:
            values = flow_values(data)
        except ValidationError as e:
            errors.update({f"flows.{side}.{k}": v for k, v in e.message_dict.items()})
            continue
        mode = values.get("queue_mode", f.queue_mode)
        if mode != SLOTS:
            values["queue_required"] = False  # обов'язковим буває лише запис на час (слоти)
        diff = [k for k, v in values.items() if getattr(f, k) != v]
        for k, v in values.items():
            setattr(f, k, v)
        try:
            f.full_clean(exclude=["point"], validate_unique=False, validate_constraints=False)
        except ValidationError as e:
            errors.update({f"flows.{side}.{k}": v for k, v in e.message_dict.items()})
            continue
        if diff or f.pk is None:
            to_save.append(f)
        if diff:
            changed.append(f"черга «{FLOW_TITLES[side].lower()}»")
    if errors:
        point.__dict__.pop("_queue_flows", None)
        raise ValidationError(errors)
    return changed, to_save


def commit_flows(point: Point, to_save: list[PointQueueSettings]) -> None:
    for f in to_save:
        f.point = point
        f.save()
    point.__dict__.pop("_queue_flows", None)


def save_flows(point: Point, flows: dict) -> list[str]:
    """Точка вже збережена: перевірити й одразу зберегти потоки."""
    changed, to_save = prepare_flows(point, flows)
    commit_flows(point, to_save)
    return changed


def side_point(trip: Trip, side: str) -> Point:
    # поточні точки рейсу: після переадресації — нова точка (trips.Trip.cur_*)
    return trip.cur_loading_point if side == SIDE.LOADING else trip.cur_unloading_point


def current_side(trip: Trip) -> str | None:
    """До якої точки машина зараз їде чи на якій стоїть."""
    if trip.status in (S.PLANNED, S.LOADING):
        return SIDE.LOADING
    if trip.status in (S.IN_TRANSIT, S.UNLOADING):
        return SIDE.UNLOADING
    return None


def visits_of(trip: Trip) -> dict[str, Visit]:
    """Чинні записи рейсу за боками (prefetch_related("queue_visits") використовується, якщо є)."""
    return {v.side: v for v in trip.queue_visits.all() if v.state != V.CANCELLED}


def visit_of(trip: Trip, side: str) -> Visit | None:
    return visits_of(trip).get(side)


def _local(dt):
    return timezone.localtime(dt) if dt else None


def slot_text(visit_or_start, end=None) -> str:
    """«29.12 10:00–11:00»."""
    if isinstance(visit_or_start, Visit):
        start, end = visit_or_start.slot_start, visit_or_start.slot_end
    else:
        start = visit_or_start
    if not start:
        return ""
    a, b = _local(start), _local(end)
    return f"{a:%d.%m} {a:%H:%M}–{b:%H:%M}" if b else f"{a:%d.%m %H:%M}"


def _journal(trip: Trip, text: str, user=None, at=None) -> None:
    """Журнал черги — у журнал рейсу: докази для простою з часом (розділ 1.5)."""
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=at or timezone.now(),
                             note=f"Черга: {text}"[:300], created_by=user if getattr(user, "pk", None) else None)


# --- Графік і слоти --------------------------------------------------------------------------------

def windows(point: Point, side: str, day: datetime.date) -> list[tuple[datetime.datetime, datetime.datetime]]:
    """Годинні вікна дня за графіком потоку (не задано — графіком точки; і його немає — цілодобово);
    день без проміжків — вихідний."""
    tz = timezone.get_current_timezone()
    schedule = flow(point, side).effective_schedule
    spans = schedule.get(DAYS[day.weekday()], []) if schedule else [["00:00", "24:00"]]
    result = []
    for a, b in spans:
        start = datetime.datetime.combine(day, datetime.time.fromisoformat(a), tzinfo=tz)
        if b == "24:00":
            end = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(0), tzinfo=tz)
        else:
            end = datetime.datetime.combine(day, datetime.time.fromisoformat(b), tzinfo=tz)
        t = start
        while t < end:
            e = min(t + HOUR, end)
            result.append((t, e))
            t = e
    return result


def free_slots(point: Point, side: str, day: datetime.date, *, exclude: Visit | None = None,
               now=None) -> list[dict]:
    """Вікна дня потоку з кількістю вільних місць (місткість — у межах свого потоку). Минулі вікна не показуємо."""
    now = now or timezone.now()
    wins = [w for w in windows(point, side, day) if w[1] > now]
    if not wins:
        return []
    taken = Visit.objects.filter(point=point, side=side, state__in=Visit.HOLDS_SLOT,
                                 slot_start__gte=wins[0][0], slot_start__lt=wins[-1][1])
    if exclude is not None and exclude.pk:
        taken = taken.exclude(pk=exclude.pk)
    starts = list(taken.values_list("slot_start", flat=True))
    cap = throughput(point, side)
    result = []
    for a, b in wins:
        n = sum(1 for s in starts if a <= s < b)
        result.append({"start": a, "end": b, "capacity": cap, "taken": n, "free": max(cap - n, 0)})
    return result


def _parse_start(value) -> datetime.datetime:
    if isinstance(value, datetime.datetime):
        dt = value
    else:
        from django.utils.dateparse import parse_datetime
        try:
            dt = parse_datetime(str(value or "").strip())
        except ValueError:
            dt = None
        if dt is None:
            raise ValidationError("Оберіть слот.")
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def _window_for(point: Point, side: str, start: datetime.datetime):
    local = _local(start)
    for a, b in windows(point, side, local.date()):
        if a == local:
            return a, b
    raise ValidationError(f"Такого слоту немає в графіку потоку «{FLOW_TITLES[side]}». Оберіть зі списку вільних.")


def suggest_slot(point: Point, side: str, after: datetime.datetime, *, exclude: Visit | None = None, now=None,
                 days: int = 3) -> tuple | None:
    """Найближчий вільний слот потоку, що ще не скінчився на момент `after` (напр. ETA машини)."""
    now = now or timezone.now()
    after = max(after, now)
    day = _local(after).date()
    for i in range(days + 1):
        for s in free_slots(point, side, day + datetime.timedelta(days=i), exclude=exclude, now=now):
            if s["end"] > after and s["free"] > 0:
                return s["start"], s["end"]
    return None


def estimated_arrival(trip: Trip):
    """ETA на вивантаження: з рейсу (водій, GPS) або від виїзду за відстанню замовлення."""
    if trip.eta_unloading_at:
        return trip.eta_unloading_at
    if trip.departed_loading_at and trip.order.distance_km:
        from tracking.services import TRUCK_SPEED_KMH
        hours = float(trip.order.distance_km) / TRUCK_SPEED_KMH  # відстань замовлення — уже дорогою
        return trip.departed_loading_at + datetime.timedelta(hours=hours)
    return None


@transaction.atomic
def book(trip: Trip, side: str, start, user=None, *, by_point: bool = False, confirmed: bool = True,
         now=None) -> tuple[Visit, bool]:
    """Забронювати чи перенести слот. Повертає (запис, чи це перенесення).

    Перевізник — при призначенні рейсу й пізніше, доки машина не прибула. Точка (відправник чи одержувач
    рейсу) — переносить уже заброньований слот; менш ніж за 12 год до слоту простій тоді рахується від
    первинного слоту (таблиця 1.5)."""
    now = now or timezone.now()
    point = side_point(trip, side)
    if not is_slots(point, side):
        raise ValidationError(f"Точка «{point.name}» ({FLOW_TITLES[side].lower()}) працює без запису на час: "
                              "слот не потрібен.")
    Point.objects.select_for_update().filter(pk=point.pk).first()  # двоє не займуть останнє місце разом
    if side == SIDE.LOADING and trip.status != S.PLANNED:
        raise ValidationError("Слот завантаження змінюють лише до прибуття машини.")
    if side == SIDE.UNLOADING and trip.status != S.IN_TRANSIT:
        raise ValidationError("Слот вивантаження бронюють після завантаження, до прибуття машини.")
    visit = visit_of(trip, side)
    if visit is not None and visit.state not in (V.BOOKED, V.NO_SHOW):
        raise ValidationError("Машина вже на точці: слот не змінюється.")
    if by_point and (visit is None or visit.slot_start is None):
        raise ValidationError("Точка переносить лише заброньований слот; бронює перевізник.")
    a, b = _window_for(point, side, _parse_start(start))
    if b <= now:
        raise ValidationError("Цей слот уже минув.")
    if side == SIDE.LOADING and a.date() != trip.date:
        raise ValidationError(f"Слот завантаження — лише на дату рейсу ({trip.date:%d.%m.%Y}).")
    taken = Visit.objects.filter(point=point, side=side, state__in=Visit.HOLDS_SLOT,
                                 slot_start__gte=a, slot_start__lt=b)
    if visit is not None and visit.pk:
        taken = taken.exclude(pk=visit.pk)
    if taken.count() >= throughput(point, side):
        raise ValidationError(f"Слот {slot_text(a, b)} уже зайнятий. Оберіть інший.")

    moved = visit is not None and visit.slot_start is not None and visit.state == V.BOOKED
    if moved and visit.slot_start == a:
        if confirmed and not visit.slot_confirmed:
            visit.slot_confirmed = True
            visit.save(update_fields=["slot_confirmed"])
            _journal(trip, f"слот {slot_text(visit)} підтверджено", user)
        return visit, False
    if visit is None:
        visit = Visit(trip=trip, side=side, point=point)
    if moved and by_point and visit.slot_start - now < POINT_MOVE_LATE and visit.original_slot_start is None:
        visit.original_slot_start = visit.slot_start
    old = slot_text(visit) if moved else ""
    visit.state = V.BOOKED
    visit.slot_start, visit.slot_end, visit.slot_confirmed = a, b, confirmed
    visit.booked_at, visit.booked_by = now, user if getattr(user, "pk", None) else None
    visit.no_show_at = visit.reminder_at = visit.late_warned_at = None
    visit.save()
    who = "точкою" if by_point else "перевізником"
    if moved:
        _journal(trip, f"слот {visit.get_side_display().lower()} перенесено {who}: {old} → {slot_text(visit)}",
                 user, now)
    elif confirmed:
        _journal(trip, f"заброньовано слот {visit.get_side_display().lower()} {slot_text(visit)}", user, now)
    else:
        _journal(trip, f"запропоновано слот вивантаження {slot_text(visit)}", user, now)
    return visit, moved


def check_booking_on_create(trip: Trip, slot, user=None, now=None) -> Visit | None:
    """Призначення рейсу (Р-2): у точці зі слотами слот можна обрати одразу; у точці з обов'язковим
    записом без слоту рейс не призначається (розділ 1.4)."""
    point = trip.cur_loading_point
    if not is_slots(point, SIDE.LOADING):
        return None
    if not slot:
        if flow(point, SIDE.LOADING).queue_required:
            raise ValidationError(f"У точці «{point.name}» запис у чергу на відвантаження обов'язковий: "
                                  "оберіть слот завантаження.")
        return None
    visit, _ = book(trip, SIDE.LOADING, slot, user, now=now)
    return visit


# --- Кроки рейсу → черга (викликається з post_save рейсу, queues/signals.py) ------------------------

def _close(visit: Visit, at) -> None:
    visit.state, visit.done_at = V.DONE, at
    visit.save(update_fields=["state", "done_at"])


def _cancel(visit: Visit) -> None:
    visit.state = V.CANCELLED
    visit.save(update_fields=["state"])


def register_arrival(visit: Visit, at, now=None) -> Visit:
    """«Я на місці»: машина стає в чергу. Відстань від точки — з останньої GPS-точки водія (якщо свіжа)."""
    point, side = visit.point, visit.side
    visit.arrived_at = at
    if is_slots(point, side):
        if visit.slot_start is None:
            visit.unbooked, visit.queued_at = True, at
            # без запису в потік з обов'язковим записом — жива черга, простій від виклику (таблиця 1.5)
            visit.idle_from_call = flow(point, side).queue_required
        elif visit.state == V.NO_SHOW or at > visit.slot_end + tolerance(point, side):
            visit.late, visit.queued_at = True, at  # слот згорів — жива черга
            visit.idle_from_call = True
        else:
            visit.queued_at = max(at, visit.slot_start)
    else:
        visit.queued_at = at
    visit.state = V.WAITING
    pos = (visit.trip.positions.filter(at__gte=at - POSITION_FRESH, at__lte=at + 5 * MIN).order_by("-at").first()
           if visit.trip_id else None)
    if pos is not None:
        _set_distance(visit, pos.lat, pos.lng)
    visit.save()
    return visit


def _set_distance(visit: Visit, lat, lng) -> None:
    d = distance_m(lat, lng, visit.point.lat, visit.point.lng)
    visit.distance_m, visit.far = int(d), d > far_limit_m()


def set_location(trip: Trip, side: str, lat, lng) -> Visit | None:
    """Координати, які телефон водія надіслав разом із «Я на місці» (точніші за останню GPS-точку)."""
    visit = visit_of(trip, side)
    if visit is None or visit.arrived_at is None or lat in (None, "") or lng in (None, ""):
        return visit
    try:
        _set_distance(visit, float(lat), float(lng))
    except (TypeError, ValueError):
        return visit
    visit.save(update_fields=["distance_m", "far"])
    return visit


def sync_trip(trip: Trip, now=None) -> None:
    """Звести записи черги з кроками рейсу. Безпечно викликати скільки завгодно разів."""
    now = now or timezone.now()
    visits = {v.side: v for v in Visit.objects.filter(trip=trip).exclude(state=V.CANCELLED).select_related("point")}
    if trip.status == S.CANCELLED:
        for v in visits.values():
            if v.state in Visit.OPEN:
                _cancel(v)
        return
    order = trip.order
    # Завантаження
    lv = visits.get(SIDE.LOADING)
    if lv is not None and lv.point_id != trip.cur_loading_point.pk and lv.arrived_at is None:
        _cancel(lv)
        lv = None
    if trip.arrived_loading_at:
        if lv is None:
            lv = Visit(trip=trip, side=SIDE.LOADING, point=trip.cur_loading_point)
        if lv.arrived_at is None:
            register_arrival(lv, trip.arrived_loading_at, now)
        if trip.departed_loading_at and lv.state != V.DONE:
            _close(lv, trip.departed_loading_at)
    # Вивантаження: запис з'являється після «Завантажено»
    if not trip.departed_loading_at:
        return
    uv = visits.get(SIDE.UNLOADING)
    if uv is not None and uv.point_id != trip.cur_unloading_point.pk and uv.arrived_at is None:
        _cancel(uv)  # точку вивантаження змінено (переадресація) — старий слот звільняється
        uv = None
    up = trip.cur_unloading_point
    if uv is None and not trip.arrived_unloading_at and is_slots(up, SIDE.UNLOADING):
        eta = estimated_arrival(trip)
        # Вікно, що містить ETA, підходить, навіть якщо ETA вже минув (машина ось-ось буде; журнал минулих днів)
        ref = min(now, eta) if eta else now
        slot = suggest_slot(up, SIDE.UNLOADING, eta or now, now=ref) if trip.status == S.IN_TRANSIT else None
        if slot:
            uv = Visit(trip=trip, side=SIDE.UNLOADING, point=up, state=V.BOOKED, slot_start=slot[0],
                       slot_end=slot[1], slot_confirmed=False, booked_at=now)
            uv.save()
            _journal(trip, f"запропоновано слот вивантаження {slot_text(uv)} (найближчий після ETA)", at=now)
    if trip.arrived_unloading_at:
        if uv is None:
            uv = Visit(trip=trip, side=SIDE.UNLOADING, point=up)
        if uv.arrived_at is None:
            register_arrival(uv, trip.arrived_unloading_at, now)
        if trip.delivered_at and uv.state != V.DONE:
            _close(uv, trip.delivered_at)


# --- Черга на точці ----------------------------------------------------------------------------------

def queue_rows(point: Point, side: str) -> list[Visit]:
    """Машини в черзі потоку точки (у черзі й викликані), за черговістю."""
    return list(Visit.objects.filter(point=point, side=side, state__in=Visit.IN_QUEUE)
                .select_related("trip__tractor", "trip__trailer", "trip__driver").order_by("queued_at", "id"))


def positions(point: Point, side: str, rows: list[Visit] | None = None) -> dict[int, dict]:
    """Номер у черзі потоку, скільки машин попереду й орієнтовне очікування для кожної машини в черзі.

    Викликані вже заїжджають — вони попереду всіх, хто чекає. Очікування = машини попереду ×
    (60 хв / пропускна здатність потоку). Поки приймання в потоці зупинено — очікування невідоме."""
    rows = queue_rows(point, side) if rows is None else rows
    called = [v for v in rows if v.state == V.CALLED]
    waiting = [v for v in rows if v.state == V.WAITING]
    paused = flow(point, side).is_paused
    per_car = 60 / throughput(point, side)
    result = {}
    for v in called:
        result[v.pk] = {"number": 0, "ahead": 0, "wait_min": 0}
    for i, v in enumerate(waiting):
        ahead = len(called) + i
        result[v.pk] = {"number": i + 1, "ahead": ahead,
                        "wait_min": None if paused else int(math.ceil(ahead * per_car))}
    return result


def position_of(visit: Visit) -> dict | None:
    return positions(visit.point, visit.side).get(visit.pk) if visit.state in Visit.IN_QUEUE else None


def _require_state(visit: Visit, states, text: str) -> None:
    if visit.state not in states:
        raise ValidationError(text)


@transaction.atomic
def call(visit: Visit, note: str, user=None, now=None) -> Visit:
    """Працівник точки: «Викликати» з вільним текстом, куди заїжджати («ваги 2, ворота Б»)."""
    now = now or timezone.now()
    if flow(visit.point, visit.side).is_paused:
        raise ValidationError(f"{FLOW_TITLES[visit.side]} зупинено: спершу відновіть його.")
    _require_state(visit, [V.WAITING, V.CALLED], "Викликати можна машину, що стоїть у черзі.")
    note = " ".join((note or "").split())[:200]
    visit.state, visit.called_at, visit.called_by, visit.call_note = V.CALLED, now, user, note
    visit.save(update_fields=["state", "called_at", "called_by", "call_note"])
    _journal(visit.trip, f"викликано на заїзд{': ' + note if note else ''}", user, now)
    return visit


@transaction.atomic
def skip(visit: Visit, user=None, now=None) -> Visit:
    """Викликаний не заїхав за 15 хв — точка пропускає його: машина повертається в кінець черги."""
    now = now or timezone.now()
    _require_state(visit, [V.CALLED], "Пропустити можна лише викликану машину.")
    if now - visit.called_at < SKIP_AFTER:
        left = int(math.ceil((SKIP_AFTER - (now - visit.called_at)).total_seconds() / 60))
        raise ValidationError(f"Водієві дається 15 хв на заїзд: пропустити можна через {left} хв.")
    visit.state, visit.queued_at, visit.skipped = V.WAITING, now, visit.skipped + 1
    visit.called_at, visit.call_note = None, ""
    visit.save(update_fields=["state", "queued_at", "skipped", "called_at", "call_note"])
    _journal(visit.trip, "викликаний не заїхав за 15 хв — пропущено, машина в кінці черги", user, now)
    return visit


@transaction.atomic
def serve(visit: Visit, user=None, now=None, by_driver: bool = False) -> Visit:
    """Машина заїхала: «На обслуговуванні» (позначає точка або водій)."""
    now = now or timezone.now()
    _require_state(visit, [V.WAITING, V.CALLED], "Машина не в черзі.")
    visit.state, visit.serving_at = V.SERVING, now
    visit.save(update_fields=["state", "serving_at"])
    _journal(visit.trip, "машина заїхала (водій)" if by_driver else "машина заїхала на обслуговування", user, now)
    return visit


def active_visits(point: Point, side: str | None = None):
    qs = Visit.objects.filter(point=point, state__in=Visit.OPEN).select_related(
        "trip__allocation__carrier", "trip__allocation__order__customer", "trip__tractor")
    return qs.filter(side=side) if side else qs


def _check_side(point: Point, side: str) -> None:
    if side not in (SIDE.LOADING, SIDE.UNLOADING):
        raise ValidationError("Оберіть потік: приймання чи відвантаження.")
    if not flow_enabled(point, side):
        raise ValidationError(f"У точки «{point.name}» немає потоку «{FLOW_TITLES[side]}» (див. призначення точки).")


@transaction.atomic
def pause(point: Point, side: str, reason: str, user=None, now=None) -> PointQueueSettings:
    """Зупинка потоку (поломка ваг, черга на території переповнена). Машини лишаються в черзі.
    Інший потік точки працює далі: млин може зупинити приймання зерна й далі відвантажувати борошно."""
    _check_side(point, side)
    reason = " ".join((reason or "").split())[:300]
    if not reason:
        raise ValidationError("Вкажіть причину: її побачать водії й перевізники.")
    ps = flow(point, side)
    ps.paused_at, ps.pause_reason, ps.paused_by = now or timezone.now(), reason, user
    ps.save()
    return ps


@transaction.atomic
def resume(point: Point, side: str, user=None) -> PointQueueSettings:
    _check_side(point, side)
    ps = flow(point, side)
    ps.paused_at, ps.pause_reason, ps.paused_by = None, "", None
    if ps.pk:
        ps.save()
    return ps


def set_tolerance(point: Point, side: str, minutes) -> PointQueueSettings:
    _check_side(point, side)
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        raise ValidationError("Допуск запізнення — ціле число хвилин.")
    if not 0 <= minutes <= 240:
        raise ValidationError("Допуск запізнення — від 0 до 240 хв.")
    ps = flow(point, side)
    ps.late_tolerance_min = minutes
    ps.save()
    return ps


# --- Простій від слоту (таблиця 1.5) ------------------------------------------------------------------

def idle_start(visit: Visit | None, now=None):
    """Від чого рахувати простій на точці. None — від прибуття (як без черги).

    - слоту не було (точка без слотів чи приїхав без запису) — від прибуття;
    - приїхав раніше слоту — від початку слоту; вчасно — від прибуття;
    - точка сама перенесла слот менш ніж за 12 год — від первинного слоту;
    - запізнився понад допуск або приїхав без запису в потік з обов'язковим записом (idle_from_call) —
      від виклику на заїзд (до виклику простій не йде)."""
    if visit is None or visit.arrived_at is None:
        return None
    if visit.late or visit.idle_from_call:
        return visit.called_at or visit.serving_at or visit.done_at or now or timezone.now()
    if visit.slot_start is None:
        return None
    base = visit.original_slot_start or visit.slot_start
    return max(base, visit.arrived_at)


def idle_starts(trip: Trip) -> dict[str, object]:
    """{"loading": час або None, "unloading": …} для trips.services.idle_time. Без прибуття — без запиту."""
    if not (trip.arrived_loading_at or trip.arrived_unloading_at) or not trip.pk:
        return {}
    # Простій від слоту чи від виклику залежить лише від записів черги рейсу. «Фінанси» й звіти підтягують
    # їх prefetch_related("queue_visits"); інакше — один запит на рейс, що вже прибув.
    visits = visits_of(trip)
    return {side: idle_start(visits.get(side)) for side in (SIDE.LOADING, SIDE.UNLOADING)}


# --- Таймери (Celery beat / manage.py queue_timers) ----------------------------------------------------

def mark_no_shows(now=None, point: Point | None = None) -> list[Visit]:
    """Слот минув + допуск, а машини немає → «Не з'явився». Слот звільняється, рейс лишається, потрібне
    нове бронювання (у точці без обов'язкового запису можна приїхати в живу чергу)."""
    now = now or timezone.now()
    qs = Visit.objects.filter(state=V.BOOKED, slot_end__lt=now).select_related("point", "trip")
    if point is not None:
        qs = qs.filter(point=point)
    done = []
    for v in qs:
        if v.slot_end + tolerance(v.point, v.side) >= now:
            continue
        with transaction.atomic():
            v.state, v.no_show_at = V.NO_SHOW, now
            v.save(update_fields=["state", "no_show_at"])
            _journal(v.trip, f"не з'явився на слот {slot_text(v)}: слот звільнено, потрібне нове бронювання", at=now)
        done.append(v)
    return done


def due_reminders(now=None) -> list[Visit]:
    now = now or timezone.now()
    qs = Visit.objects.filter(state=V.BOOKED, reminder_at__isnull=True, slot_start__gt=now,
                              slot_start__lte=now + REMIND_BEFORE).select_related("point", "trip")
    result = list(qs)
    Visit.objects.filter(pk__in=[v.pk for v in result]).update(reminder_at=now)
    return result


def due_late_warnings(now=None) -> list[Visit]:
    """Машина за ETA не встигає на слот вивантаження (ETA пізніше за кінець слоту)."""
    now = now or timezone.now()
    qs = (Visit.objects.filter(state=V.BOOKED, side=SIDE.UNLOADING, late_warned_at__isnull=True,
                               trip__status=S.IN_TRANSIT, trip__incident_since__isnull=True,
                               slot_end__gt=now)
          .select_related("point", "trip"))
    result = [v for v in qs if v.trip.eta_unloading_at and v.trip.eta_unloading_at > v.slot_end]
    Visit.objects.filter(pk__in=[v.pk for v in result]).update(late_warned_at=now)
    return result


def due_idle(now=None) -> list[Visit]:
    """Простій почався: машина на точці довше за безкоштовний час (норма замовлення для свого боку)."""
    now = now or timezone.now()
    qs = (Visit.objects.filter(state__in=Visit.ON_SITE, idle_notified_at__isnull=True, arrived_at__isnull=False)
          .select_related("point", "trip__allocation__order"))
    result = []
    for v in qs:
        terms = v.trip.allocation  # норма з договору-заявки (узгодження, хвиля 5)
        free = terms.loading_free_hours if v.side == SIDE.LOADING else terms.unloading_free_hours
        start = idle_start(v, now) or v.arrived_at
        if start + datetime.timedelta(hours=float(free)) <= now:
            result.append(v)
    Visit.objects.filter(pk__in=[v.pk for v in result]).update(idle_notified_at=now)
    return result


def run_timers(now=None) -> dict:
    """Усі таймери черги разом, зі сповіщеннями. Повторний запуск безпечний (кожне сповіщення — раз)."""
    from . import alerts

    now = now or timezone.now()
    reminders = due_reminders(now)
    for v in reminders:
        alerts.reminder(v)
    late = due_late_warnings(now)
    for v in late:
        alerts.late(v)
    no_shows = mark_no_shows(now)
    for v in no_shows:
        alerts.no_show(v)
    idle = due_idle(now)
    for v in idle:
        alerts.idle_started(v)
    return {"reminders": len(reminders), "late": len(late), "no_show": len(no_shows), "idle": len(idle)}


# --- Дані для екранів ------------------------------------------------------------------------------------

def visit_data(visit: Visit, pos: dict | None = None, now=None) -> dict:
    """Стан машини на точці для кабінету й сторінки водія (без грошей)."""
    now = now or timezone.now()
    ps = flow(visit.point, visit.side)
    start = idle_start(visit, now) or visit.arrived_at
    end = visit.done_at
    return {
        "id": visit.pk, "side": visit.side, "side_display": visit.get_side_display(),
        "point": flow_brief(visit.point, visit.side),
        "idle_from_call": visit.idle_from_call,
        "state": visit.state, "state_display": visit.get_state_display(),
        "slot_start": visit.slot_start, "slot_end": visit.slot_end, "slot_confirmed": visit.slot_confirmed,
        "original_slot_start": visit.original_slot_start,
        "arrived_at": visit.arrived_at, "late": visit.late, "unbooked": visit.unbooked,
        "far": visit.far, "distance_m": visit.distance_m,
        "called_at": visit.called_at, "call_note": visit.call_note, "skipped": visit.skipped,
        "serving_at": visit.serving_at, "done_at": visit.done_at, "no_show_at": visit.no_show_at,
        "number": (pos or {}).get("number"), "ahead": (pos or {}).get("ahead"),
        "wait_min": (pos or {}).get("wait_min"),
        "paused": ps.is_paused, "pause_reason": ps.pause_reason,
        "idle_from": start if visit.arrived_at else None,
        "on_site_min": (int(((end or now) - visit.arrived_at).total_seconds() // 60) if visit.arrived_at else None),
    }


def trip_queue(trip: Trip, now=None) -> dict:
    """Черга рейсу: обидва боки з номером у черзі (картка рейсу, сторінка водія)."""
    result = {}
    for side, v in visits_of(trip).items():
        result[side] = visit_data(v, position_of(v), now)
    return result


def driver_queue(trip: Trip, now=None) -> dict | None:
    """Для сторінки водія: точка, до якої він зараз їде або на якій стоїть (слот, номер, виклик)."""
    side = current_side(trip)
    if side is None:
        return None
    point = side_point(trip, side)
    v = visit_of(trip, side)
    if v is None:
        ps = flow(point, side)
        return {"side": side, "state": None, "point": flow_brief(point, side),
                "paused": ps.is_paused, "pause_reason": ps.pause_reason}
    return visit_data(v, position_of(v), now)


def progress_note(trip: Trip, step: str) -> str:
    """Доповнення до сповіщення про крок рейсу (notifications.events.trip_progress): номер у черзі,
    «далеко від точки», запропонований слот вивантаження й ETA («стала в чергу до вас»)."""
    try:
        if step in ("arrive_loading", "arrive_unloading"):
            v = visit_of(trip, SIDE.LOADING if step == "arrive_loading" else SIDE.UNLOADING)
            if v is None:
                return ""
            parts = []
            if flow(v.point, v.side).queue_mode != NO_QUEUE and v.state in Visit.IN_QUEUE:
                pos = position_of(v) or {}
                if pos.get("number"):
                    parts.append(f"У черзі №{pos['number']}, попереду {pos['ahead']}")
            if v.far:
                parts.append(f"⚠ далеко від точки: {v.distance_m / 1000:.1f} км".replace(".", ","))
            if v.unbooked:
                parts.append("без запису на слот" + (" — запис обов'язковий, простій від виклику на заїзд"
                                                     if v.idle_from_call else ""))
            elif v.late:
                parts.append("запізнилася понад допуск — слот згорів, жива черга")
            return (". " + "; ".join(parts) + ".") if parts else ""
        if step == "load":
            v = visit_of(trip, SIDE.UNLOADING)
            eta = estimated_arrival(trip)
            parts = []
            if eta:
                parts.append(f"орієнтовне прибуття {_local(eta):%d.%m %H:%M}")
            if v is not None and v.slot_start:
                parts.append(f"слот вивантаження {slot_text(v)}"
                             + ("" if v.slot_confirmed else " (запропоновано, чекає підтвердження перевізника)"))
            return (". Стала в чергу: " + ", ".join(parts) + ".") if parts else ""
    except Exception:  # noqa: BLE001 — доповнення не повинно ламати саме сповіщення
        return ""
    return ""
