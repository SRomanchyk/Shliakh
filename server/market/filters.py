"""Фільтри «Доступних замовлень»: однакові для списку, карти й збережених пошуків.

Параметри (усі необов'язкові; неправильні значення мовчки ігноруються):
    q, date_from, date_to   — як у api/filters.filter_orders (слова пошуку; період завантаження перетинається)
    load_area=ID            — одиниця КАТОТТГ будь-якого рівня (область, район, громада, населений пункт):
                              точка завантаження лежить у ній
    unload_area=ID          — те саме для точки вивантаження (зазвичай область)
    cargo_type=ID           — вид вантажу
    body=grain              — тип кузова
    lat, lng, radius_km     — точка завантаження не далі radius_km від центру (по прямій)

Чому центр радіуса задає сам перевізник (натиском на карті, своїм місцем або точкою довідника):
в офіційному кодифікаторі КАТОТТГ немає координат населених пунктів. Див. питання до Сергія у звіті.
"""

import math
from decimal import Decimal

from django.db.models import Q, QuerySet

from points.models import Point, Territory, distance_m

KEYS = ("q", "date_from", "date_to", "load_area", "unload_area", "cargo_type", "body", "lat", "lng", "radius_km")
MAX_RADIUS_KM = 1000


def _int(params, key) -> int | None:
    v = str(params.get(key) or "").strip()
    return int(v) if v.isdigit() else None


def _float(params, key) -> float | None:
    try:
        v = float(str(params.get(key) or "").strip().replace(",", "."))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def center(params) -> tuple[float, float, float] | None:
    """(широта, довгота, радіус км) або None, якщо радіус не задано чи задано неправильно."""
    lat, lng, radius = _float(params, "lat"), _float(params, "lng"), _float(params, "radius_km")
    if lat is None or lng is None or not radius or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng, min(max(radius, 1.0), MAX_RADIUS_KM)


def area_ids(territory_id: int):
    """Підзапит: сама одиниця КАТОТТГ і все, що в неї входить (до 4 рівнів униз)."""
    t = territory_id
    return Territory.objects.filter(
        Q(pk=t) | Q(parent_id=t) | Q(parent__parent_id=t) | Q(parent__parent__parent_id=t)
        | Q(parent__parent__parent__parent_id=t)
    ).values("pk")


def points_within(lat: float, lng: float, radius_km: float) -> list[int]:
    """Точки довідника в радіусі: спершу грубий квадрат у базі (за індексом lat/lng), потім точна відстань."""
    d_lat = radius_km / 111.0
    d_lng = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.05))
    box = Point.objects.filter(
        lat__range=(Decimal(str(lat - d_lat)), Decimal(str(lat + d_lat))),
        lng__range=(Decimal(str(lng - d_lng)), Decimal(str(lng + d_lng))),
    ).values_list("id", "lat", "lng")
    return [pk for pk, plat, plng in box if distance_m(lat, lng, plat, plng) <= radius_km * 1000]


def apply(qs: QuerySet, params) -> QuerySet:
    """Фільтри ринку, крім q і дат (їх застосовує api.filters.filter_orders)."""
    if (t := _int(params, "load_area")) is not None:
        qs = qs.filter(loading_point__settlement_id__in=area_ids(t))
    if (t := _int(params, "unload_area")) is not None:
        qs = qs.filter(unloading_point__settlement_id__in=area_ids(t))
    if (c := _int(params, "cargo_type")) is not None:
        qs = qs.filter(cargo_type_id=c)
    if body := str(params.get("body") or "").strip():
        qs = qs.filter(body=body)
    if c := center(params):
        qs = qs.filter(loading_point_id__in=points_within(*c))
    return qs


def clean(params) -> dict:
    """Лише відомі ключі з непорожніми значеннями — так фільтри зберігаються в збереженому пошуку."""
    out = {}
    for k in KEYS:
        v = str(params.get(k) or "").strip()
        if v:
            out[k] = v[:100]
    return out


def labels(params) -> dict:
    """Назви для показу: області й населені пункти фільтрів (кабінет показує їх у полях фільтра)."""
    out = {}
    for key in ("load_area", "unload_area"):
        if (t := _int(params, key)) is not None:
            obj = Territory.objects.filter(pk=t).select_related("parent__parent__parent").first()
            if obj:
                out[key] = obj.label if obj.category in ("O", "K") else obj.full_label
    if (c := _int(params, "cargo_type")) is not None:
        from orders.models import CargoType
        obj = CargoType.objects.filter(pk=c).first()
        if obj:
            out["cargo_type"] = obj.name
    if body := str(params.get("body") or "").strip():
        from fleet.models import body_choices
        out["body"] = dict(body_choices()).get(body, body)
    return out


def describe(params) -> str:
    """Опис фільтрів одним рядком: «завантаження: Полтавська обл.; Пшениця; зерновоз; 50 км від центру»."""
    names = labels(params)
    parts = []
    if "load_area" in names:
        parts.append(f"завантаження: {names['load_area']}")
    if "unload_area" in names:
        parts.append(f"вивантаження: {names['unload_area']}")
    if c := center(params):
        parts.append(f"до {c[2]:g} км від обраного місця")
    if "cargo_type" in names:
        parts.append(names["cargo_type"])
    if "body" in names:
        parts.append(names["body"])
    df, dt = params.get("date_from"), params.get("date_to")
    if df or dt:
        parts.append(f"дати {df or '…'} — {dt or '…'}")
    if q := str(params.get("q") or "").strip():
        parts.append(f"«{q}»")
    return "; ".join(parts) or "усі доступні замовлення"
