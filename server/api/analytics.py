"""Дашборди за період (рішення 30.12.2026, хвиля 5): замовнику, перевізнику, складу й оператору.

GET /api/analytics/<роль>/?date_from=РРРР-ММ-ДД&date_to=РРРР-ММ-ДД — роль: customer, carrier, shipper,
consignee. Період — за датою рейсу (як фільтр «Рейсів», щоб цифра вела рівно на ті самі рейси).
Без дат — останні 30 днів; найдовший період — PERIOD_MAX_DAYS.

Правила доступу ті самі, що в кабінеті (api/access.py):
- рахуються лише рейси, де моя компанія в цій ролі; роль, якої в компанії немає, — 403;
- суми (фрахт, дохід, ставки, простій і недостача в грн, резерви) — лише посадам із правом «суми»
  (керівник, логіст, бухгалтер; диспетчер — ні, рішення 28.12.2026); складу сум немає зовсім;
- одержувач бачить лише завантажені машини, що їдуть до нього (як у списку рейсів).

Агрегати рахує база (annotate/aggregate за днями й групами). Простій, вчасність і недостачу понад норму —
Python за тими самими правилами, що й картка рейсу (trips.services.idle_time, trips.compensation), по
рейсах періоду, підвантажених одним запитом із пов'язаними записами (без запиту на кожен рейс).

Кожна таблиця вивантажується в Excel: /api/reports/analytics/?role=…&section=…&date_from=…&date_to=…
(SECTIONS нижче — колонки файлу; колонки з грошима отримують лише ті, хто бачить суми).
Сторінка оператора в адмінці — api/analytics_admin.py.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import (
    Avg, Case, Count, DecimalField, DurationField, ExpressionWrapper, F, Q, Sum, When,
)
from django.db.models.functions import Coalesce, ExtractHour, ExtractIsoWeekDay, Least, Round
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from fleet import doc_checks
from fleet.models import Driver, Tractor, Trailer
from orders.models import Order
from queues.models import Visit
from trips.compensation import shortage_calc
from trips.models import Review, Trip
from trips.services import idle_time

from . import access
from .export import DATE, HOURS, INT, PERCENT, TONNES, UAH, Col, Export, Sheet

S = Trip.Status
CUSTOMER, CARRIER, SHIPPER, CONSIGNEE = access.CUSTOMER, access.CARRIER, access.SHIPPER, access.CONSIGNEE
ROLES = (CUSTOMER, CARRIER, SHIPPER, CONSIGNEE)
ROLE_FLAG = {CUSTOMER: "is_customer", CARRIER: "is_carrier", SHIPPER: "is_shipper", CONSIGNEE: "is_consignee"}
PERIOD_DEFAULT_DAYS = 30
PERIOD_MAX_DAYS = 400  # сезон із запасом; довші періоди — реєстрами
TOP = 15  # рядків у таблицях «топ»
ZERO = Decimal("0")
CENT = Decimal("0.01")

# --- Вирази для бази ------------------------------------------------------------------------------
O = "allocation__order__"
DEC = DecimalField(max_digits=14, decimal_places=2)
# Вага рейсу: фактична на вивантаженні, до того — планова (як плата платформи й прогрес замовлення)
WEIGHT = Coalesce("unloaded_t", "planned_t", output_field=DEC)
# Вага для фрахту за тонну (ПС-14, trips.compensation.freight_weight): за вибором у замовленні
FREIGHT_WEIGHT = Case(
    When(unloaded_t__isnull=True, then=F("planned_t")),
    When(Q(**{f"{O}freight_weight": Order.FreightWeight.LOADED}, loaded_t__isnull=False), then=F("loaded_t")),
    When(Q(**{f"{O}freight_weight": Order.FreightWeight.MIN}, loaded_t__isnull=False),
         then=Least("loaded_t", "unloaded_t")),
    default=F("unloaded_t"), output_field=DEC,
)
# Фрахт рейсу, як billing.services.amounts: ставка × вага або ставка за рейс; округлено до копійки
FREIGHT = Round(Case(
    When(**{f"{O}rate_unit": Order.RateUnit.PER_T}, then=F("allocation__rate") * FREIGHT_WEIGHT),
    default=F("allocation__rate"), output_field=DEC,
), 2, output_field=DEC)
PAID = Q(allocation__own_fleet=False)  # свій транспорт замовника: без фрахту й плати (рішення 30.12.2026)
DELIVERED = Q(status=S.DELIVERED)


def _dur(end, start):
    return ExpressionWrapper(F(end) - F(start), output_field=DurationField())


def _hours(td) -> Decimal | None:
    if td is None:
        return None
    return (Decimal(td.total_seconds()) / 3600).quantize(CENT)


def _d(v) -> Decimal:
    return (v or ZERO).quantize(CENT) if isinstance(v, Decimal) else Decimal(v or 0).quantize(CENT)


def _pct(part, whole) -> Decimal | None:
    return (Decimal(part) * 100 / Decimal(whole)).quantize(Decimal("0.1")) if whole else None


def _per_t(money, tonnes) -> Decimal | None:
    return (money / tonnes).quantize(CENT) if tonnes else None


# --- Період ---------------------------------------------------------------------------------------

def _date(params, key):
    raw = (params.get(key) or "").strip()
    if not raw:
        return None
    try:
        value = parse_date(raw) if len(raw) == 10 else None
    except ValueError:
        value = None
    if value is None:
        raise ValidationError({"detail": f"Дата {key} має бути у форматі РРРР-ММ-ДД."})
    return value


def period(params) -> tuple[datetime.date, datetime.date]:
    today = timezone.localdate()
    d_to = _date(params, "date_to") or today
    d_from = _date(params, "date_from") or d_to - datetime.timedelta(days=PERIOD_DEFAULT_DAYS - 1)
    if d_from > d_to:
        raise ValidationError({"detail": "Початок періоду пізніше за кінець."})
    if (d_to - d_from).days + 1 > PERIOD_MAX_DAYS:
        raise ValidationError({"detail": f"Найдовший період — {PERIOD_MAX_DAYS} днів."})
    return d_from, d_to


# --- Хто я в цій ролі -----------------------------------------------------------------------------

def role_ids(user, role: str) -> set[int]:
    """Мої компанії в цій ролі. Ролі, якої немає, — 403 з поясненням."""
    if role not in ROLES:
        raise ValidationError({"detail": "Невідома роль: customer, carrier, shipper або consignee."})
    ids = set(access.companies(user).filter(**{ROLE_FLAG[role]: True}).values_list("id", flat=True))
    if not ids:
        raise PermissionDenied("Ваша компанія не має цієї ролі на платформі.")
    return ids


def base_trips(role: str, ids, d_from, d_to):
    """Рейси періоду, де моя компанія в цій ролі (без скасованих)."""
    qs = Trip.objects.filter(date__gte=d_from, date__lte=d_to).exclude(status=S.CANCELLED)
    if role == CUSTOMER:
        return qs.filter(**{f"{O}customer_id__in": ids})
    if role == CARRIER:
        return qs.filter(allocation__carrier_id__in=ids)
    if role == SHIPPER:
        return qs.filter(**{f"{O}shipper_id__in": ids})
    # одержувач (поточний, з урахуванням переадресації) — лише завантажені машини, як у списку рейсів
    return qs.filter(Trip.consignee_q(ids), access.LOADED)


def _trip_list(qs):
    """Рейси для розрахунків у Python (простій, вчасність, недостача): одним запитом з усім потрібним."""
    return list(qs.select_related(
        f"{O}cargo_type", f"{O}loading_point", f"{O}unloading_point", "allocation__carrier",
        "loading_point_override", "unloading_point_override", "driver", "tractor",
    ).prefetch_related("queue_visits").order_by("date", "id"))


def _by_day(qs, tonnes_field: str, money: bool = False) -> list[dict]:
    """Рейси за днями: кількість, тонни (лише доставлені — за вагою з талона), за потреби — фрахт."""
    ann = {"trips": Count("id"), "delivered": Count("id", filter=DELIVERED),
           "tonnes": Sum(tonnes_field, filter=DELIVERED if tonnes_field == "unloaded_t" else Q())}
    if money:
        ann["freight"] = Sum(FREIGHT, filter=PAID)
    rows = qs.order_by().values("date").annotate(**ann).order_by("date")
    return [{"date": r["date"], "trips": r["trips"], "delivered": r["delivered"], "tonnes": _d(r["tonnes"]),
             **({"freight": _d(r["freight"])} if money else {})} for r in rows]


def _on_time(t: Trip) -> bool | None:
    """Вчасно — прибув на завантаження не пізніше дня рейсу (і до кінця вікна завантаження, якщо в замовленні
    вказано години). None — ще не прибув."""
    if not t.arrived_loading_at:
        return None
    local = timezone.localtime(t.arrived_loading_at)
    if local.date() != t.date:
        return local.date() < t.date
    end = t.order.loading_time_to
    return end is None or local.time() <= end


def _idle_totals(trips) -> dict:
    hours = {"loading": ZERO, "unloading": ZERO}
    amount = {"loading": ZERO, "unloading": ZERO}
    per_trip = {}
    for t in trips:
        if not (t.arrived_loading_at or t.arrived_unloading_at):
            continue
        idle = idle_time(t)
        per_trip[t.id] = idle
        for side in ("loading", "unloading"):
            p = idle[side]
            if p["over_hours"]:
                hours[side] += p["over_hours"]
                if not t.allocation.own_fleet:
                    amount[side] += p["amount"] or ZERO
    return {"hours": hours, "amount": amount, "per_trip": per_trip}


def _shortage(trips) -> dict:
    """Недостача за талонами: тонни (усього й понад норму), рейси понад норму, компенсація за ціною вантажу."""
    out = {"shortage_t": ZERO, "over_t": ZERO, "over_trips": 0, "amount": ZERO, "weighed": 0, "per_trip": {}}
    for t in trips:
        calc = shortage_calc(t)
        if calc is None:
            continue
        out["weighed"] += 1
        out["per_trip"][t.id] = calc
        if calc["shortage_t"] > 0:
            out["shortage_t"] += calc["shortage_t"]
        if calc["over_t"] > 0:
            out["over_t"] += calc["over_t"]
            out["over_trips"] += 1
            out["amount"] += calc["amount"] or ZERO
    return out


# --- Замовник -------------------------------------------------------------------------------------

def customer_data(user, ids, d_from, d_to) -> dict:
    money = access.sees_money(user)
    qs = base_trips(CUSTOMER, ids, d_from, d_to)
    trips = _trip_list(qs)
    idle = _idle_totals(trips)
    short = _shortage(trips)

    totals = qs.order_by().aggregate(
        trips=Count("id"), delivered=Count("id", filter=DELIVERED), tonnes=Sum("unloaded_t", filter=DELIVERED),
        freight=Sum(FREIGHT, filter=PAID), weight=Sum(WEIGHT, filter=PAID),
        own=Count("id", filter=Q(allocation__own_fleet=True)),
    )
    # резерв оплати: лише рейси за підписаним договором (не свій транспорт)
    signed = qs.filter(PAID, allocation__contract_status="signed")
    pay = signed.order_by().aggregate(
        reserved=Count("id", filter=Q(payment__isnull=False)),
        not_reserved=Count("id", filter=Q(payment__isnull=True)),
        reserved_uah=Sum("payment__reserved_amount"),
        not_reserved_uah=Sum(FREIGHT, filter=Q(payment__isnull=True)),
    )
    summary = {
        "trips": totals["trips"], "delivered": totals["delivered"], "tonnes": _d(totals["tonnes"]),
        "own_fleet_trips": totals["own"],
        "shortage_t": short["shortage_t"], "shortage_over_t": short["over_t"], "shortage_trips": short["over_trips"],
        "idle_hours": idle["hours"]["loading"] + idle["hours"]["unloading"],
        "reserved_trips": pay["reserved"], "not_reserved_trips": pay["not_reserved"],
    }
    if money:
        summary.update({
            "freight": _d(totals["freight"]), "rate_per_t": _per_t(_d(totals["freight"]), totals["weight"]),
            "shortage_uah": short["amount"].quantize(CENT),
            "idle_uah": (idle["amount"]["loading"] + idle["amount"]["unloading"]).quantize(CENT),
            "reserved_uah": _d(pay["reserved_uah"]), "not_reserved_uah": _d(pay["not_reserved_uah"]),
        })

    # план проти факту по замовленнях, що перетинаються з періодом
    T = "allocations__trips_set__"
    orders = (Order.objects.filter(customer_id__in=ids, date_to__gte=d_from, date_from__lte=d_to)
              .exclude(status__in=[Order.Status.DRAFT, Order.Status.CANCELLED])
              .annotate(fact=Sum(f"{T}unloaded_t", filter=Q(**{f"{T}status": S.DELIVERED})),
                        done=Count(f"{T}id", filter=Q(**{f"{T}status": S.DELIVERED})),
                        assigned=Count(f"{T}id", filter=~Q(**{f"{T}status": S.CANCELLED})))
              .select_related("loading_point", "unloading_point").order_by("-date_from", "-number")[:TOP * 2])
    order_rows = [{
        "order_id": o.id, "number": o.number, "cargo": o.cargo_name,
        "route": f"{o.loading_point.name} → {o.unloading_point.name}", "status": o.get_status_display(),
        "plan_t": o.total_t, "fact_t": _d(o.fact), "percent": _pct(o.fact or 0, o.total_t),
        "trips_done": o.done, "trips_assigned": o.assigned,
    } for o in orders]

    route_rows = []
    if money:
        rows = (qs.filter(PAID).order_by()
                .values(f"{O}loading_point_id", f"{O}loading_point__name", f"{O}unloading_point_id",
                        f"{O}unloading_point__name")
                .annotate(trips=Count("id"), tonnes=Sum(WEIGHT), freight=Sum(FREIGHT)).order_by("-freight")[:TOP])
        route_rows = [{"route": f"{r[f'{O}loading_point__name']} → {r[f'{O}unloading_point__name']}",
                       "trips": r["trips"], "tonnes": _d(r["tonnes"]), "freight": _d(r["freight"]),
                       "rate_per_t": _per_t(_d(r["freight"]), r["tonnes"])} for r in rows]

    # рейтинг перевізників: вчасність прибуття на завантаження, недостача понад норму, оцінка за вчасність
    stats = defaultdict(lambda: {"trips": 0, "arrived": 0, "on_time": 0, "weighed": 0, "shortage_t": ZERO,
                                 "over_trips": 0})
    names = {}
    for t in trips:
        if t.allocation.own_fleet:
            continue
        c = t.allocation.carrier
        names[c.id] = str(c)
        s = stats[c.id]
        s["trips"] += 1
        ok = _on_time(t)
        if ok is not None:
            s["arrived"] += 1
            s["on_time"] += int(ok)
        calc = short["per_trip"].get(t.id)
        if calc:
            s["weighed"] += 1
            s["shortage_t"] += max(calc["shortage_t"], ZERO)
            s["over_trips"] += int(calc["over_t"] > 0)
    marks = dict(Review.objects.filter(trip__in=qs, punctuality__isnull=False).order_by().values("carrier_id")
                 .annotate(a=Avg("punctuality")).values_list("carrier_id", "a"))
    carrier_rows = [{
        "carrier_id": cid, "carrier": names[cid], "trips": s["trips"], "arrived": s["arrived"],
        "on_time_pct": _pct(s["on_time"], s["arrived"]), "weighed": s["weighed"],
        "shortage_t": s["shortage_t"], "over_trips": s["over_trips"],
        "punctuality_mark": round(marks[cid], 1) if marks.get(cid) is not None else None,
    } for cid, s in stats.items()]
    carrier_rows.sort(key=lambda r: (-(r["on_time_pct"] or 0), r["shortage_t"], r["carrier"]))

    idle_rows = [
        {"side": "Завантаження", "hours": idle["hours"]["loading"],
         **({"amount": idle["amount"]["loading"].quantize(CENT)} if money else {})},
        {"side": "Вивантаження", "hours": idle["hours"]["unloading"],
         **({"amount": idle["amount"]["unloading"].quantize(CENT)} if money else {})},
    ]
    return {"summary": summary, "sections": {
        "by_day": _by_day(qs, "unloaded_t"), "orders": order_rows, "routes": route_rows,
        "carriers": carrier_rows, "idle": idle_rows,
    }, "money": money}


# --- Перевізник -----------------------------------------------------------------------------------

def _days(start: datetime.date, end: datetime.date, d_from, d_to) -> set[datetime.date]:
    start, end = max(start, d_from), min(end, d_to)
    return {start + datetime.timedelta(days=i) for i in range((end - start).days + 1)} if start <= end else set()


def _local_date(dt):
    return timezone.localtime(dt).date() if dt else None


def expiring_docs(ids, today=None) -> list[dict]:
    """Документи автопарку, що спливають за FLEET_DOC_WARN_DAYS днів або вже прострочені (без періоду)."""
    today = today or timezone.localdate()
    edge = today + datetime.timedelta(days=doc_checks.warn_days())
    rows = []
    vehicles = [(Tractor, "Тягач"), (Trailer, "Причіп")]
    for model, noun in vehicles:
        for v in model.objects.filter(carrier_id__in=ids, is_active=True, archived_at__isnull=True,
                                      ownership_valid_to__lte=edge).order_by("ownership_valid_to"):
            rows.append({"what": f"{noun} {v.plate}", "doc": "право власності чи користування",
                         "date": v.ownership_valid_to})
    for d in Driver.objects.filter(Q(license_valid_to__lte=edge) | Q(medical_valid_to__lte=edge),
                                   carrier_id__in=ids, is_active=True):
        if d.license_valid_to and d.license_valid_to <= edge:
            rows.append({"what": d.full_name, "doc": "посвідчення водія", "date": d.license_valid_to})
        if d.medical_valid_to and d.medical_valid_to <= edge:
            rows.append({"what": d.full_name, "doc": "медична довідка", "date": d.medical_valid_to})
    for r in rows:
        r["days_left"] = (r["date"] - today).days
    return sorted(rows, key=lambda r: r["date"])


def carrier_data(user, ids, d_from, d_to) -> dict:
    money = access.sees_money(user)
    qs = base_trips(CARRIER, ids, d_from, d_to)
    trips = _trip_list(qs)
    idle = _idle_totals(trips)
    short = _shortage(trips)
    totals = qs.order_by().aggregate(
        trips=Count("id"), delivered=Count("id", filter=DELIVERED), tonnes=Sum("unloaded_t", filter=DELIVERED),
        freight=Sum(FREIGHT, filter=PAID), weight=Sum(WEIGHT, filter=PAID),
    )
    summary = {
        "trips": totals["trips"], "delivered": totals["delivered"], "tonnes": _d(totals["tonnes"]),
        "idle_hours": idle["hours"]["loading"] + idle["hours"]["unloading"],
        "shortage_t": short["shortage_t"], "shortage_trips": short["over_trips"],
    }
    if money:
        summary.update({"revenue": _d(totals["freight"]),
                        "rate_per_t": _per_t(_d(totals["freight"]), totals["weight"])})

    # завантаженість машин: дні в рейсі (від прибуття на завантаження до приймання) за період
    period_days = (d_to - d_from).days + 1
    busy = defaultdict(set)
    trip_count = defaultdict(int)
    plates = {}
    for t in trips:
        plates[t.tractor_id] = t.tractor.plate
        trip_count[t.tractor_id] += 1
        start = _local_date(t.arrived_loading_at) or t.date
        end = _local_date(t.delivered_at) or _local_date(t.arrived_unloading_at) \
            or _local_date(t.departed_loading_at) or start
        if t.status in Trip.ACTIVE and not t.delivered_at:
            end = max(end, min(timezone.localdate(), d_to))  # ще в дорозі — зайнята до сьогодні
        busy[t.tractor_id] |= _days(start, end, d_from, d_to)
    for tr in Tractor.objects.filter(carrier_id__in=ids, is_active=True, archived_at__isnull=True):
        plates.setdefault(tr.id, tr.plate)
    truck_rows = sorted(({
        "tractor_id": tid, "plate": plate, "trips": trip_count.get(tid, 0), "busy_days": len(busy.get(tid, ())),
        "idle_days": period_days - len(busy.get(tid, ())), "percent": _pct(len(busy.get(tid, ())), period_days),
    } for tid, plate in plates.items()), key=lambda r: (-r["busy_days"], r["plate"]))

    # де чекаємо найдовше: від прибуття до виїзду (завантаження) чи приймання (вивантаження)
    waits = defaultdict(lambda: {"visits": 0, "total": ZERO, "max": ZERO, "over": ZERO})
    point_names = {}
    for t in trips:
        sides = (("loading", t.cur_loading_point, t.arrived_loading_at, t.departed_loading_at),
                 ("unloading", t.cur_unloading_point, t.arrived_unloading_at, t.delivered_at))
        for side, point, start, end in sides:
            if not (start and end):
                continue
            hours = _hours(end - start)
            w = waits[(point.id, side)]
            point_names[point.id] = point.name
            w["visits"] += 1
            w["total"] += hours
            w["max"] = max(w["max"], hours)
            over = idle["per_trip"].get(t.id, {}).get(side, {}).get("over_hours")
            w["over"] += over or ZERO
    point_rows = sorted(({
        "point": point_names[pid], "side": "Завантаження" if side == "loading" else "Вивантаження",
        "visits": w["visits"], "avg_hours": (w["total"] / w["visits"]).quantize(CENT), "max_hours": w["max"],
        "over_hours": w["over"],
    } for (pid, side), w in waits.items()), key=lambda r: -r["avg_hours"])[:TOP]

    # недостача по водіях
    drivers = defaultdict(lambda: {"weighed": 0, "shortage_t": ZERO, "over_trips": 0})
    driver_names = {}
    for t in trips:
        calc = short["per_trip"].get(t.id)
        if not calc or not t.driver_id:
            continue
        driver_names[t.driver_id] = (t.driver.full_name, t.driver.last_name)
        d = drivers[t.driver_id]
        d["weighed"] += 1
        d["shortage_t"] += max(calc["shortage_t"], ZERO)
        d["over_trips"] += int(calc["over_t"] > 0)
    driver_rows = sorted(({
        "driver_id": did, "driver": driver_names[did][0], "search": driver_names[did][1], **d,
        "avg_t": (d["shortage_t"] / d["weighed"]).quantize(Decimal("0.001")) if d["weighed"] else None,
    } for did, d in drivers.items()), key=lambda r: (-r["shortage_t"], r["driver"]))

    return {"summary": summary, "sections": {
        "by_day": _by_day(qs, "unloaded_t", money=money), "trucks": truck_rows, "points": point_rows,
        "drivers": driver_rows, "docs": expiring_docs(ids),
    }, "money": money}


# --- Склад: відправник і одержувач ----------------------------------------------------------------

SITE = {
    # роль: (прибув, поїхав/прийнято, вага, бік черги)
    SHIPPER: ("arrived_loading_at", "departed_loading_at", "loaded_t", Visit.Side.LOADING),
    CONSIGNEE: ("arrived_unloading_at", "delivered_at", "unloaded_t", Visit.Side.UNLOADING),
}


def site_data(user, role, ids, d_from, d_to) -> dict:
    arrived, left, weight, side = SITE[role]
    qs = base_trips(role, ids, d_from, d_to)
    came = qs.filter(**{f"{arrived}__isnull": False})
    totals = came.order_by().aggregate(
        cars=Count("id"), tonnes=Sum(weight),
        stay=Avg(_dur(left, arrived), filter=Q(**{f"{left}__isnull": False})),
    )
    visits = Visit.objects.filter(trip__in=qs, side=side).order_by().aggregate(
        skipped=Coalesce(Sum("skipped"), 0), no_show=Count("id", filter=Q(state=Visit.State.NO_SHOW)),
        called=Count("id", filter=Q(called_at__isnull=False)),
    )
    weighed = qs.filter(loaded_t__isnull=False, unloaded_t__isnull=False)
    diff = weighed.exclude(loaded_t=F("unloaded_t"))
    summary = {
        "cars": totals["cars"], "tonnes": _d(totals["tonnes"]), "avg_stay_hours": _hours(totals["stay"]),
        "called": visits["called"], "skipped": visits["skipped"], "no_show": visits["no_show"],
        "weighed": weighed.count(), "discrepancies": diff.count(),
    }
    days = (came.order_by().annotate(day=F("date")).values("day")
            .annotate(cars=Count("id"), tonnes=Sum(weight), stay=Avg(_dur(left, arrived))).order_by("day"))
    day_rows = [{"date": r["day"], "cars": r["cars"], "tonnes": _d(r["tonnes"]), "avg_stay_hours": _hours(r["stay"])}
                for r in days]
    # пікові години: день тижня × година прибуття (київський час)
    heat = (came.order_by().annotate(wd=ExtractIsoWeekDay(arrived), h=ExtractHour(arrived))
            .values("wd", "h").annotate(n=Count("id")))
    heat_rows = [{"weekday": r["wd"], "hour": r["h"], "cars": r["n"]} for r in heat]
    carriers = (weighed.order_by().values("allocation__carrier_id", "allocation__carrier__name")
                .annotate(trips=Count("id"), with_diff=Count("id", filter=~Q(loaded_t=F("unloaded_t"))),
                          diff_t=Sum(F("loaded_t") - F("unloaded_t"), output_field=DEC))
                .order_by("-with_diff", "-diff_t")[:TOP])
    carrier_rows = [{"carrier_id": r["allocation__carrier_id"], "carrier": r["allocation__carrier__name"],
                     "trips": r["trips"], "with_diff": r["with_diff"], "diff_t": _d(r["diff_t"]),
                     "percent": _pct(r["with_diff"], r["trips"])} for r in carriers]
    return {"summary": summary, "sections": {"by_day": day_rows, "heatmap": heat_rows, "carriers": carrier_rows},
            "money": False}


def build(user, role: str, d_from, d_to) -> dict:
    ids = role_ids(user, role)
    if role == CUSTOMER:
        data = customer_data(user, ids, d_from, d_to)
    elif role == CARRIER:
        data = carrier_data(user, ids, d_from, d_to)
    else:
        data = site_data(user, role, ids, d_from, d_to)
    return {"role": role, "date_from": d_from, "date_to": d_to, **data}


@api_view(["GET"])
def analytics(request, role):
    d_from, d_to = period(request.query_params)
    return Response(build(request.user, role, d_from, d_to))


# --- Вивантаження в Excel (реєстр «analytics» у report_views) -------------------------------------
# (ключ, заголовок, вид, лише з правом «суми»)
SECTIONS = {
    CUSTOMER: {
        "by_day": ("Перевезено за днями", [("date", "Дата рейсу", DATE, False), ("trips", "Рейсів", INT, False),
                                           ("delivered", "Доставлено", INT, False),
                                           ("tonnes", "Перевезено, т", TONNES, False)]),
        "orders": ("План і факт по замовленнях", [
            ("number", "Замовлення", INT, False), ("cargo", "Вантаж", None, False), ("route", "Маршрут", None, False),
            ("status", "Статус", None, False), ("plan_t", "План, т", TONNES, False),
            ("fact_t", "Факт, т", TONNES, False), ("percent", "Виконано, %", PERCENT, False),
            ("trips_done", "Рейсів доставлено", INT, False), ("trips_assigned", "Рейсів призначено", INT, False)]),
        "routes": ("Фрахт по маршрутах", [
            ("route", "Маршрут", None, False), ("trips", "Рейсів", INT, False), ("tonnes", "Тонн", TONNES, False),
            ("freight", "Фрахт, грн", UAH, True), ("rate_per_t", "Середня ставка, грн/т", UAH, True)]),
        "carriers": ("Рейтинг перевізників", [
            ("carrier", "Перевізник", None, False), ("trips", "Рейсів", INT, False),
            ("arrived", "Прибуло на завантаження", INT, False), ("on_time_pct", "Вчасно, %", PERCENT, False),
            ("weighed", "Зважено двічі", INT, False), ("shortage_t", "Недостача, т", TONNES, False),
            ("over_trips", "Рейсів з недостачею понад норму", INT, False),
            ("punctuality_mark", "Оцінка вчасності (1–5)", PERCENT, False)]),
        "idle": ("Простої понад норму", [("side", "Де", None, False), ("hours", "Годин", HOURS, False),
                                          ("amount", "Сума, грн", UAH, True)]),
    },
    CARRIER: {
        "by_day": ("Рейси й тонни за днями", [
            ("date", "Дата рейсу", DATE, False), ("trips", "Рейсів", INT, False),
            ("delivered", "Доставлено", INT, False), ("tonnes", "Перевезено, т", TONNES, False),
            ("freight", "Дохід (фрахт), грн", UAH, True)]),
        "trucks": ("Завантаженість машин", [
            ("plate", "Тягач", None, False), ("trips", "Рейсів", INT, False), ("busy_days", "Днів у рейсі", INT, False),
            ("idle_days", "Днів без рейсу", INT, False), ("percent", "Зайнятість, %", PERCENT, False)]),
        "points": ("Де чекаємо найдовше", [
            ("point", "Точка", None, False), ("side", "Де", None, False), ("visits", "Заїздів", INT, False),
            ("avg_hours", "Середньо, год", HOURS, False), ("max_hours", "Найдовше, год", HOURS, False),
            ("over_hours", "Понад норму, год", HOURS, False)]),
        "drivers": ("Недостача по водіях", [
            ("driver", "Водій", None, False), ("weighed", "Зважено рейсів", INT, False),
            ("shortage_t", "Недостача, т", TONNES, False), ("avg_t", "У середньому на рейс, т", TONNES, False),
            ("over_trips", "Понад норму, рейсів", INT, False)]),
        "docs": ("Документи, що спливають", [
            ("what", "Що", None, False), ("doc", "Документ", None, False), ("date", "Діє до", DATE, False),
            ("days_left", "Днів лишилось", INT, False)]),
    },
}
_SITE_SECTIONS = {
    "by_day": ("Машини за днями", [("date", "Дата рейсу", DATE, False), ("cars", "Машин", INT, False),
                                   ("tonnes", "Тонн", TONNES, False),
                                   ("avg_stay_hours", "Від прибуття до виїзду, год", HOURS, False)]),
    "heatmap": ("Пікові години", [("weekday", "День тижня (1 — пн)", INT, False), ("hour", "Година", INT, False),
                                  ("cars", "Машин", INT, False)]),
    "carriers": ("Розбіжності ваги", [
        ("carrier", "Перевізник", None, False), ("trips", "Зважено рейсів", INT, False),
        ("with_diff", "З розбіжністю", INT, False), ("diff_t", "Різниця, т", TONNES, False),
        ("percent", "Частка, %", PERCENT, False)]),
}
SECTIONS[SHIPPER] = SECTIONS[CONSIGNEE] = _SITE_SECTIONS


def analytics_report(request) -> Export:
    params = request.query_params
    role, section = params.get("role") or "", params.get("section") or ""
    spec = SECTIONS.get(role, {}).get(section)
    if spec is None:
        raise ValidationError({"detail": "Невідомий розділ аналітики."})
    d_from, d_to = period(params)
    data = build(request.user, role, d_from, d_to)
    title, cols = spec
    cols = [c for c in cols if not c[3] or data["money"]]
    rows = data["sections"][section]
    return Export(f"analityka-{role}-{section}", [Sheet(
        title[:31], [Col(c[1], c[2]) if c[2] else Col(c[1], width=28) for c in cols],
        ([r.get(c[0]) for c in cols] for r in rows),
    )])


