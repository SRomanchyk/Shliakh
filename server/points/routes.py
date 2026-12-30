"""Маршрут дорогами між двома точками: зі збереженого (points.Route) або із сервісу маршрутів.

Якщо сервіс не підключено чи недоступний — ``None``: кабінети показують відстань по прямій.
"""

import logging

from integrations import IntegrationError
from integrations.routing import get_router

from .models import Point, Route

log = logging.getLogger(__name__)


def road_route(a: Point, b: Point, *, fetch: bool = True) -> Route | None:
    if a.lat is None or a.lng is None or b.lat is None or b.lng is None:
        return None
    route = Route.objects.filter(from_point=a, to_point=b).first()
    if route and route.matches(a, b):
        return route
    if not fetch:
        return None
    try:
        res = get_router().route((float(a.lat), float(a.lng)), (float(b.lat), float(b.lng)))
    except IntegrationError as e:
        log.info("Маршрут %s → %s не пораховано: %s", a.pk, b.pk, e)
        return None
    route, _ = Route.objects.update_or_create(from_point=a, to_point=b, defaults={
        "from_lat": a.lat, "from_lng": a.lng, "to_lat": b.lat, "to_lng": b.lng,
        "km": res.km, "path": res.path, "provider": res.provider,
    })
    return route
