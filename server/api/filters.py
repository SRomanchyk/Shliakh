"""Фільтри, пошук і сортування великих списків (рейси, замовлення, ринок) — на сервері.

Одна функція на список, щоб і кабінет, і експорт CSV (звіти) брали рівно ті самі рядки:
    qs = filters.filter_trips(access.trips(user), request.query_params)

Параметри запиту (усі необов'язкові):
    status=planned,loading        — статуси через кому
    date_from=2027-07-01          — рейси: дата завантаження від…; замовлення: період перетинається з…
    date_to=2027-07-31            — …до (включно)
    q=ВН2731                      — пошук: кілька слів — усі мають знайтися (у будь-якому з полів)
    order=12                      — рейси одного замовлення
    role=customer|carrier|shipper|consignee — лише ті, де моя компанія в цій ролі
    sort=eta                      — рейси: спершу ті, що прибувають раніше (інакше — найновіші вгорі)
    dispute=1                     — рейси з відкритим спором (позначка, а не статус: рейс іде далі)
    incident=1                    — рейси з позначкою «Інцидент» (ДТП, поломка)

Неправильні значення (неіснуюча дата, невідома роль) мовчки ігноруються — список не ламається.
Перевірки доступу тут немає: на вхід завжди подається набір з `access.py`.
"""

import re

from django.db.models import Count, F, Q, QuerySet
from django.utils.dateparse import parse_date

from orders.models import Allocation
from trips.models import Trip

from . import access

# Українські номери пишуть і кирилицею, і латиницею (літери однакові на вигляд): шукаємо обидва варіанти.
_CYR = "АВЕІКМНОРСТХ"
_LAT = "ABEIKMHOPCTX"
TO_LAT = str.maketrans(_CYR + _CYR.lower(), _LAT + _LAT.lower())
TO_CYR = str.maketrans(_LAT + _LAT.lower(), _CYR + _CYR.lower())

# «1042/03»: № замовлення й рейсу в ньому — стара нумерація ТТН, і досі зручна для пошуку (хвиля 5)
ORDER_REF = re.compile(r"(\d+)/(\d+)")

ROLES = (access.CUSTOMER, access.CARRIER, access.SHIPPER, access.CONSIGNEE)


def _date(params, key):
    try:
        return parse_date((params.get(key) or "").strip())
    except ValueError:  # правильна форма, але неіснуюча дата, напр. 2027-02-30
        return None


def statuses(params) -> list[str]:
    return [s for s in (params.get("status") or "").split(",") if s]


def words(params) -> list[str]:
    """Слова пошуку; до 5, щоб довгий рядок не робив важкий запит."""
    return (params.get("q") or "").split()[:5]


def plate_variants(word: str) -> set[str]:
    w = word.replace("-", "").replace(" ", "")
    return {w, w.translate(TO_LAT), w.translate(TO_CYR)}


def _any_plate(fields, word) -> Q:
    q = Q()
    for v in plate_variants(word):
        for f in fields:
            q |= Q(**{f"{f}__icontains": v})
    return q


def role(params) -> str | None:
    r = params.get("role")
    return r if r in ROLES else None


# --- Рейси ---------------------------------------------------------------------------------

TRIP_ROLE_FIELD = {
    access.CUSTOMER: "allocation__order__customer_id__in",
    access.CARRIER: "allocation__carrier_id__in",
    access.SHIPPER: "allocation__order__shipper_id__in",
    access.CONSIGNEE: None,  # переадресація: поточний одержувач рейсу — Trip.consignee_q
}


def filter_trips(qs: QuerySet, params, user=None, *, with_status: bool = True) -> QuerySet:
    """Рейси за параметрами запиту. with_status=False — усе, крім статусу (для лічильників вкладок).
    user потрібен лише для role=…; без нього роль ігнорується."""
    if with_status and statuses(params):
        qs = qs.filter(status__in=statuses(params))
    if (params.get("order") or "").isdigit():
        qs = qs.filter(allocation__order_id=int(params["order"]))
    if params.get("dispute") in ("1", "true"):
        qs = qs.filter(open_disputes__gt=0)
    if params.get("incident") in ("1", "true"):
        qs = qs.filter(incident_since__isnull=False)
    if d := _date(params, "date_from"):
        qs = qs.filter(date__gte=d)
    if d := _date(params, "date_to"):
        qs = qs.filter(date__lte=d)
    if user is not None and (r := role(params)):
        ids = access.company_ids(user)
        qs = qs.filter(Trip.consignee_q(ids)) if r == access.CONSIGNEE else qs.filter(**{TRIP_ROLE_FIELD[r]: ids})
    for w in words(params):
        q = (
            Q(ttn_number__icontains=w) | Q(platform_code__icontains=w)  # хвиля 5: і за кодом платформи
            | _any_plate(["tractor__plate", "trailer__plate"], w)
            | Q(driver__last_name__icontains=w) | Q(driver__first_name__icontains=w)
            | Q(allocation__order__cargo_name__icontains=w)
            | Q(allocation__carrier__name__icontains=w)
        )
        if w.isdigit():
            q |= Q(allocation__order__number=int(w))
        if m := ORDER_REF.fullmatch(w):  # «1042/03» — № замовлення й рейсу в ньому (стара нумерація ТТН)
            q |= Q(allocation__order__number=int(m[1]), seq=int(m[2]))
        qs = qs.filter(q)
    return qs


def sort_trips(qs: QuerySet, params) -> QuerySet:
    """Стабільний порядок: однакові дати не «стрибають» між сторінками завдяки id в кінці."""
    if params.get("sort") == "eta":
        return qs.order_by(F("eta_unloading_at").asc(nulls_last=True), "-date", "-id")
    return qs.order_by("-date", "-seq", "-id")


# --- Замовлення й ринок --------------------------------------------------------------------

ORDER_ROLE_FIELD = {
    access.CUSTOMER: "customer_id__in",
    access.SHIPPER: "shipper_id__in",
    access.CONSIGNEE: "consignee_id__in",
}


def filter_orders(qs: QuerySet, params, user=None, *, with_status: bool = True) -> QuerySet:
    """Замовлення за параметрами запиту. Дати — перетин періоду замовлення з [date_from; date_to]."""
    if with_status and statuses(params):
        qs = qs.filter(status__in=statuses(params))
    if d := _date(params, "date_from"):
        qs = qs.filter(date_to__gte=d)
    if d := _date(params, "date_to"):
        qs = qs.filter(date_from__lte=d)
    if user is not None and (r := role(params)):
        ids = access.company_ids(user)
        if r == access.CARRIER:  # підзапитом, без DISTINCT: частин у замовленні може бути кілька
            qs = qs.filter(pk__in=Allocation.objects.filter(carrier_id__in=ids).values("order_id"))
        else:
            qs = qs.filter(**{ORDER_ROLE_FIELD[r]: ids})
    for w in words(params):
        q = (
            Q(cargo_name__icontains=w)
            | Q(loading_point__name__icontains=w) | Q(unloading_point__name__icontains=w)
            | Q(customer__name__icontains=w) | Q(shipper__name__icontains=w) | Q(consignee__name__icontains=w)
        )
        if w.isdigit():
            q |= Q(number=int(w))
        qs = qs.filter(q)
    return qs


def flag_counts(qs: QuerySet) -> dict[str, int]:
    """Скільки рейсів із позначками «спір» і «інцидент» — для вкладки «Зі спором» (один запит)."""
    return qs.order_by().aggregate(
        dispute=Count("id", filter=Q(open_disputes__gt=0), distinct=True),
        incident=Count("id", filter=Q(incident_since__isnull=False), distinct=True),
    )


def status_counts(qs: QuerySet) -> dict[str, int]:
    """Скільки записів у кожному статусі — для лічильників у вкладках (один запит)."""
    rows = qs.order_by().values_list("status").annotate(n=Count("id", distinct=True))
    return {status: n for status, n in rows}
