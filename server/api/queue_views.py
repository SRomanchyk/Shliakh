"""Електронна черга й слоти на точках (хвиля 2, задачі 2.2–2.5; правила — queues/services.py).

Склад (відправник на завантаженні, одержувач на вивантаженні):
- GET  queue/points/                       — мої точки з чергою й лічильниками
- GET  queue/points/<id>/?date=            — екран черги: «Їдуть до мене / У черзі / На обслуговуванні»
- POST queue/points/<id>/pause|resume|settings — зупинити/відновити приймання, допуск запізнення
- POST queue/visits/<id>/call|skip|serve   — викликати на заїзд («ваги 2»), пропустити, «заїхала»
- GET  /api/reports/queue/?point=&tab=     — кожна вкладка в Excel (report_views.REPORTS)

Перевізник і всі учасники рейсу:
- GET  queue/points/<id>/slots/?date=&trip= — вільні слоти точки на дату (призначення рейсу)
- GET  trips/<id>/queue/                   — черга рейсу: слот, № у черзі, очікування, простій (без грошей)
- POST trips/<id>/queue/book/              — забронювати / перенести / підтвердити слот

Видимість — як у рейсах (api/access.py): одержувач бачить машину лише після завантаження (розрив 2);
відправник-не-замовник — лише машини, що їдуть до нього на завантаження, і свою чергу (рішення 29.12).
Телефон водія складу не показуємо — лише ПІБ.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from companies import roles as perm
from points.models import Point
from queues import alerts
from queues import services as q
from queues.models import Visit
from trips.models import Trip

from . import access
from .actions import validation_errors
from .export import DATE, DATETIME, INT, TONNES, Col, Export, Sheet

V, SIDE = Visit.State, Visit.Side
TABS = ("coming", "queue", "serving")
TAB_TITLES = {"coming": "Їдуть до мене", "queue": "У черзі", "serving": "На обслуговуванні"}


# --- Хто що бачить і робить на точці -------------------------------------------------------------------

def _loading_at(point, prefix: str = "") -> Q:
    """Рейси, що вантажаться в цій точці (поточна точка рейсу, з урахуванням переїзду)."""
    return (Q(**{f"{prefix}loading_point_override": point})
            | Q(**{f"{prefix}loading_point_override__isnull": True, f"{prefix}allocation__order__loading_point": point}))


def _unloading_at(point, prefix: str = "") -> Q:
    """Рейси, що вивантажуються в цій точці (поточна точка рейсу, з урахуванням переадресації)."""
    return (Q(**{f"{prefix}unloading_point_override": point})
            | Q(**{f"{prefix}unloading_point_override__isnull": True, f"{prefix}allocation__order__unloading_point": point}))


def _site_trips(user, point: Point):
    """Рейси цієї точки, у яких моя компанія — склад: відправник (завантаження) чи одержувач (вивантаження,
    лише завантажені машини)."""
    ids = access.company_ids(user)
    return Trip.objects.filter(
        (_loading_at(point) & Q(allocation__order__shipper_id__in=ids))
        | (_unloading_at(point) & Trip.consignee_q(ids) & access.LOADED)
    )


def _my_point(user, pk) -> Point:
    return get_object_or_404(access.points(user), pk=pk)


def _sides(user, point: Point) -> set[str]:
    """Боки точки, якими моя компанія користується як склад."""
    comps = list(access.companies(user))
    sides = set()
    if point.for_loading and any(c.is_shipper for c in comps):
        sides.add(SIDE.LOADING)
    if point.for_unloading and any(c.is_consignee for c in comps):
        sides.add(SIDE.UNLOADING)
    return sides


def _can_manage_point(user, point: Point) -> bool:
    """Зупинити приймання й змінити допуск — власник складу; поки власника немає — склад, що працює з точкою."""
    if not access.can(user, perm.POINTS):
        return False
    ids = access.company_ids(user)
    if point.company_id:
        return point.company_id in ids
    return bool(_sides(user, point))


def _site_visit(user, pk) -> Visit:
    """Машина в черзі, якою керує мій склад (відправник рейсу на завантаженні, одержувач — на вивантаженні)."""
    access.require_writable(user)
    access.require(user, perm.TRIPS)
    ids = access.company_ids(user)
    visit = get_object_or_404(
        Visit.objects.select_related("point", "trip__allocation__order", "trip__tractor", "trip__allocation__carrier"),
        Q(side=SIDE.LOADING, trip__allocation__order__shipper_id__in=ids)
        | (Q(side=SIDE.UNLOADING) & Trip.consignee_q(ids, "trip__")),
        pk=pk,
    )
    return visit


def _day(value) -> datetime.date:
    day = parse_date(str(value or "").strip()) if value else None
    return day or timezone.localdate()


def _iso(dt):
    return dt.isoformat() if dt else None


# --- Рядки вкладок -----------------------------------------------------------------------------------

def _trip_cols(t: Trip) -> dict:
    o = t.allocation.order
    return {
        "trip_id": t.id, "ttn_number": t.ttn_number, "date": t.date, "status": t.status,
        "status_display": t.get_status_display(), "cargo": o.cargo_name,
        "tractor": t.tractor.plate, "trailer": t.trailer.plate if t.trailer_id else "",
        "driver": t.driver.full_name if t.driver_id else "", "carrier": str(t.allocation.carrier),
        "planned_t": t.planned_t, "loaded_t": t.loaded_t, "incident": t.incident_since is not None,
    }


def _rows(user, point: Point, tab: str, day: datetime.date, now=None) -> list[dict]:
    now = now or timezone.now()
    trips = _site_trips(user, point).select_related(
        "allocation__order", "allocation__carrier", "tractor", "trailer", "driver")
    if tab == "coming":
        coming = list(trips.filter(
            (_loading_at(point) & Q(status=Trip.Status.PLANNED, date=day))
            | (_unloading_at(point) & Q(status=Trip.Status.IN_TRANSIT))
        ))
        visits = {(v.trip_id, v.side): v for v in Visit.objects.filter(
            trip__in=[t.id for t in coming], point=point).exclude(state=V.CANCELLED)}
        rows = []
        for t in coming:
            side = SIDE.LOADING if t.status == Trip.Status.PLANNED else SIDE.UNLOADING
            v = visits.get((t.id, side))
            eta = None
            if side == SIDE.UNLOADING and t.incident_since is None:
                from tracking.services import estimate_eta
                eta = estimate_eta(t)
            rows.append({**_trip_cols(t), "side": side, "side_display": SIDE(side).label,
                         "visit_id": v.pk if v else None, "state": v.state if v else None,
                         "state_display": v.get_state_display() if v else "Без запису",
                         "slot_start": v.slot_start if v else None, "slot_end": v.slot_end if v else None,
                         "slot_confirmed": v.slot_confirmed if v else None, "eta": eta})
        far = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)
        rows.sort(key=lambda r: (r["slot_start"] or r["eta"] or far, r["ttn_number"]))
        return rows
    mine = set(trips.values_list("id", flat=True))
    if tab == "queue":
        all_rows = q.queue_rows(point)
        pos = q.positions(point, all_rows)
        visits = [v for v in all_rows if v.trip_id in mine]
    else:
        start = datetime.datetime.combine(day, datetime.time(0), tzinfo=timezone.get_current_timezone())
        visits = list(Visit.objects.filter(point=point, trip_id__in=mine).filter(
            Q(state=V.SERVING) | Q(state=V.DONE, done_at__gte=start, done_at__lt=start + datetime.timedelta(days=1))
        ).select_related("trip__tractor", "trip__trailer", "trip__driver").order_by("-serving_at", "-done_at"))
        pos = {}
    trip_map = {t.id: t for t in trips.filter(id__in=[v.trip_id for v in visits])}
    rows = []
    for v in visits:
        t = trip_map[v.trip_id]
        data = q.visit_data(v, pos.get(v.pk), now)
        rows.append({**_trip_cols(t), **{k: data[k] for k in (
            "side", "side_display", "state", "state_display", "slot_start", "slot_end", "arrived_at", "late",
            "unbooked", "far", "distance_m", "called_at", "call_note", "skipped", "serving_at", "done_at",
            "number", "ahead", "wait_min", "on_site_min", "idle_from")},
            "visit_id": v.pk,
            "can_skip": bool(v.state == V.CALLED and v.called_at and now - v.called_at >= q.SKIP_AFTER)})
    return rows


def _point_info(user, point: Point) -> dict:
    ps = q.point_settings(point)
    return {
        "id": point.id, "name": point.name, "address": point.address, "use": point.use,
        "mode": point.queue_mode, "mode_display": point.get_queue_mode_display(),
        "required": point.queue_required, "throughput_per_hour": q.throughput(point),
        "hours": point.hours, "late_tolerance_min": ps.late_tolerance_min,
        "paused": ps.is_paused, "paused_at": ps.paused_at, "pause_reason": ps.pause_reason,
        "can_manage": _can_manage_point(user, point), "can_act": access.can(user, perm.TRIPS),
        "sides": sorted(_sides(user, point)),
    }


def _expire(point: Point) -> None:
    """«Не з'явився» — ліниво, щойно хтось відкрив чергу (без Redis розклад не працює)."""
    for v in q.mark_no_shows(point=point):
        alerts.no_show(v)


# --- Склад: екран черги --------------------------------------------------------------------------------

@api_view(["GET"])
def queue_points(request):
    """Мої точки-склади з лічильниками: їдуть сьогодні, у черзі, на обслуговуванні."""
    result = []
    today = timezone.localdate()
    for p in access.points(request.user).order_by("name"):
        if not _sides(request.user, p):
            continue
        trips = _site_trips(request.user, p)
        ids = list(trips.values_list("id", flat=True))
        result.append({
            **_point_info(request.user, p),
            "coming": trips.filter((_loading_at(p) & Q(status=Trip.Status.PLANNED, date=today))
                                   | (_unloading_at(p) & Q(status=Trip.Status.IN_TRANSIT))).count(),
            "in_queue": Visit.objects.filter(point=p, trip_id__in=ids, state__in=Visit.IN_QUEUE).count(),
            "serving": Visit.objects.filter(point=p, trip_id__in=ids, state=V.SERVING).count(),
        })
    return Response(result)


@api_view(["GET"])
def queue_point(request, pk):
    point = _my_point(request.user, pk)
    if not _sides(request.user, point):
        raise PermissionDenied("Черга точки — для складу: вантажовідправника чи вантажоодержувача.")
    _expire(point)
    day = _day(request.query_params.get("date"))
    return Response({
        "point": _point_info(request.user, point), "date": day,
        "tabs": {tab: _rows(request.user, point, tab, day) for tab in TABS},
    })


@api_view(["POST"])
@validation_errors
def queue_point_action(request, pk, action):
    access.require_writable(request.user)
    point = _my_point(request.user, pk)
    if not _can_manage_point(request.user, point):
        raise PermissionDenied("Приймання точки зупиняє власник складу (посада з правом змінювати точки).")
    if action == "pause":
        q.pause(point, request.data.get("reason"), request.user)
        alerts.paused(point, True, q.point_settings(point).pause_reason, request.user)
    elif action == "resume":
        q.resume(point, request.user)
        alerts.paused(point, False, actor=request.user)
    elif action == "settings":
        q.set_tolerance(point, request.data.get("late_tolerance_min"))
    else:
        return Response({"detail": "Невідома дія."}, status=404)
    return Response(_point_info(request.user, point))


@api_view(["POST"])
@validation_errors
def visit_action(request, pk, action):
    visit = _site_visit(request.user, pk)
    if action == "call":
        q.call(visit, request.data.get("note") or "", request.user)
        alerts.called(visit, request.user)
    elif action == "skip":
        q.skip(visit, request.user)
    elif action == "serve":
        q.serve(visit, request.user)
    else:
        return Response({"detail": "Невідома дія."}, status=404)
    return Response(q.visit_data(visit, q.positions(visit.point).get(visit.pk)))


# --- Слоти й черга рейсу --------------------------------------------------------------------------------

def _slots_json(slots) -> list[dict]:
    return [{"start": _iso(s["start"]), "end": _iso(s["end"]), "free": s["free"], "capacity": s["capacity"]}
            for s in slots]


@api_view(["GET"])
def point_slots(request, pk):
    """Вільні слоти точки на дату. Точки — спільний довідник; видно лише кількість місць, без чужих рейсів."""
    point = get_object_or_404(Point, pk=pk)
    trip = None
    if request.query_params.get("trip"):
        trip = access.trips(request.user).filter(pk=request.query_params["trip"]).first()
    exclude = None
    if trip is not None:
        side = SIDE.LOADING if trip.order.loading_point_id == point.pk else SIDE.UNLOADING
        exclude = q.visit_of(trip, side)
    day = _day(request.query_params.get("date"))
    return Response({
        "point": {"id": point.id, "name": point.name, "mode": point.queue_mode, "required": point.queue_required,
                  "hours": point.hours, "throughput_per_hour": q.throughput(point)},
        "date": day,
        "slots": _slots_json(q.free_slots(point, day, exclude=exclude)) if q.is_slots(point) else [],
    })


def _can_book(user, trip: Trip, roles: set[str], side: str) -> str | None:
    """Хто бронює: «carrier» — перевізник; «point» — склад переносить заброньований слот; None — ніхто."""
    if not access.can(user, perm.TRIPS) or access.blocked_company(user) is not None:
        return None
    point = q.side_point(trip, side)
    if not q.is_slots(point):
        return None
    status_ok = trip.status == (Trip.Status.PLANNED if side == SIDE.LOADING else Trip.Status.IN_TRANSIT)
    if not status_ok:
        return None
    v = q.visit_of(trip, side)
    if v is not None and v.state not in (V.BOOKED, V.NO_SHOW):
        return None
    if access.CARRIER in roles:
        return "carrier"
    site_role = access.SHIPPER if side == SIDE.LOADING else access.CONSIGNEE
    if site_role in roles and v is not None and v.slot_start and v.state == V.BOOKED:
        return "point"
    return None


def _visible_sides(user, trip: Trip, roles: set[str]) -> list[str]:
    """Одержувач — лише вивантаження; відправник (не замовник і не перевізник) — лише завантаження."""
    if roles & {access.CUSTOMER, access.CARRIER}:
        return [SIDE.LOADING, SIDE.UNLOADING]
    sides = []
    if access.SHIPPER in roles:
        sides.append(SIDE.LOADING)
    if access.CONSIGNEE in roles:
        sides.append(SIDE.UNLOADING)
    return sides


@api_view(["GET"])
def trip_queue(request, pk):
    trip = get_object_or_404(access.trips(request.user).select_related(
        "allocation__order__loading_point", "allocation__order__unloading_point"), pk=pk)
    roles = access.trip_roles(request.user, trip)
    for side in (SIDE.LOADING, SIDE.UNLOADING):
        _expire(q.side_point(trip, side))
    visits = q.trip_queue(trip)
    result = {"sides": {}}
    for side in _visible_sides(request.user, trip, roles):
        point = q.side_point(trip, side)
        who = _can_book(request.user, trip, roles, side)
        v = visits.get(side)
        entry = {
            "point": {"id": point.id, "name": point.name, "mode": point.queue_mode,
                      "mode_display": point.get_queue_mode_display(), "required": point.queue_required},
            "visit": v, "can_book": who, "slots": [], "suggestion": None,
        }
        if who:
            if side == SIDE.LOADING:
                days = [trip.date]
            else:
                eta = q.estimated_arrival(trip) or timezone.now()
                d0 = timezone.localtime(max(eta, timezone.now())).date()
                days = [d0, d0 + datetime.timedelta(days=1)]
                exclude = q.visit_of(trip, side)
                sug = q.suggest_slot(point, eta, exclude=exclude)
                if sug:
                    entry["suggestion"] = {"start": _iso(sug[0]), "end": _iso(sug[1])}
            exclude = q.visit_of(trip, side)
            entry["slots"] = [s for d in days for s in _slots_json(q.free_slots(point, d, exclude=exclude))]
        result["sides"][side] = entry
    return Response(result)


@api_view(["POST"])
@validation_errors
def trip_queue_book(request, pk):
    access.require_writable(request.user)
    access.require(request.user, perm.TRIPS)
    trip = get_object_or_404(access.trips(request.user).select_related("allocation__order"), pk=pk)
    side = request.data.get("side")
    if side not in (SIDE.LOADING, SIDE.UNLOADING):
        raise ValidationError("Вкажіть бік: завантаження чи вивантаження.")
    roles = access.trip_roles(request.user, trip)
    who = _can_book(request.user, trip, roles, side)
    if who is None:
        raise PermissionDenied("Слот бронює перевізник; склад може лише перенести заброньований слот, "
                               "доки машина не прибула.")
    visit, moved = q.book(trip, side, request.data.get("start"), request.user, by_point=(who == "point"))
    alerts.slot_booked(visit, request.user, moved=moved, by_point=(who == "point"))
    return Response(q.visit_data(visit))


# --- Excel: кожна вкладка екрана черги -------------------------------------------------------------------

def queue_report(request) -> Export:
    """Черга точки: ?point=<id>&tab=coming|queue|serving&date=РРРР-ММ-ДД (як на екрані)."""
    from rest_framework.exceptions import ValidationError as BadRequest

    params = request.query_params
    try:
        point = access.points(request.user).get(pk=int(params.get("point") or 0))
    except (Point.DoesNotExist, ValueError):
        raise BadRequest({"point": ["Оберіть свою точку."]})
    if not _sides(request.user, point):
        raise PermissionDenied("Черга точки — для складу: вантажовідправника чи вантажоодержувача.")
    tabs = [params.get("tab")] if params.get("tab") in TABS else list(TABS)
    day = _day(params.get("date"))
    cols = [
        Col("Вкладка", width=16), Col("Бік", width=14), Col("№ у черзі", INT), Col("ТТН", width=16),
        Col("Дата рейсу", DATE), Col("Вантаж"), Col("Тягач", width=11), Col("Причіп", width=11),
        Col("Водій", width=24), Col("Перевізник", width=24), Col("План, т", TONNES), Col("Завантажено, т", TONNES),
        Col("Стан", width=18), Col("Слот з", DATETIME), Col("Слот до", DATETIME), Col("Очікуване прибуття", DATETIME),
        Col("Прибув", DATETIME), Col("Викликано", DATETIME), Col("Куди заїжджати", width=20),
        Col("Заїхав", DATETIME), Col("Завершено", DATETIME), Col("На точці, хв", INT), Col("Очікування, хв", INT),
        Col("Позначки", width=30),
    ]

    def marks(r):
        m = []
        if r.get("far"):
            m.append(f"далеко від точки ({r.get('distance_m') or 0} м)")
        if r.get("late"):
            m.append("запізнився понад допуск")
        if r.get("unbooked"):
            m.append("без запису")
        if r.get("skipped"):
            m.append(f"пропущено {r['skipped']} раз(и)")
        if r.get("incident"):
            m.append("інцидент")
        return "; ".join(m)

    def rows():
        for tab in tabs:
            for r in _rows(request.user, point, tab, day):
                yield [TAB_TITLES[tab], r["side_display"], r.get("number") or None, r["ttn_number"], r["date"],
                       r["cargo"], r["tractor"], r["trailer"], r["driver"], r["carrier"], r["planned_t"],
                       r["loaded_t"], r["state_display"], r.get("slot_start"), r.get("slot_end"), r.get("eta"),
                       r.get("arrived_at"), r.get("called_at"), r.get("call_note", ""), r.get("serving_at"),
                       r.get("done_at"), r.get("on_site_min"), r.get("wait_min"), marks(r)]

    return Export("cherga", [Sheet(f"Черга {day:%d.%m}", cols, rows())])
