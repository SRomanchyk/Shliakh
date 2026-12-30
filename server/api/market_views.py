"""Карта замовлень для перевізника (як на DimRia): мітки на карті, деталі угоди, збережені пошуки.

Список — `actions.market` (сторінками), карта — `market_map` (усі мітки одним легким запитом: лише
координати, сума й кілька слів), деталі — `market_detail` (окремим запитом, коли натиснули мітку).
Фільтри однакові для всіх трьох — `market/filters.py`.
"""

from django.db import transaction
from django.db.models import prefetch_related_objects
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from market import filters as market_filters
from market import services as market_services
from market.models import SavedSearch
from orders.models import Offer, Order
from points.models import distance_m
from points.routes import road_route
from trips.models import Trip, customer_rating

from . import access, bulk, serializers as s
from .customer_review_views import can_see_customer_reviews

# Скільки міток віддає карта за раз. Більше — кабінет просить звузити фільтри (область, дати).
MAP_LIMIT = 3000


def _route_url(lp, up) -> str:
    """Маршрут у Google Maps — посиланням, без вбудованої карти Google і без ключів (рішення 28.12.2026)."""
    return f"https://www.google.com/maps/dir/?api=1&origin={lp.lat},{lp.lng}&destination={up.lat},{up.lng}&travelmode=driving"


@api_view(["GET"])
def market_map(request):
    """Мітки доступних замовлень: точка завантаження й сума заявки. Бюджет бачать усі посади, що працюють
    з ринком, зокрема диспетчер — щоб запропонувати ставку (рішення 29.12.2026, хвиля 2). Суми договорів,
    рахунки й «Фінанси» диспетчеру й далі закриті (access.sees_money)."""
    user = request.user
    qs = market_services.orders_for(user, request.query_params).order_by("date_from", "id")
    rows = list(qs.values(
        "id", "number", "loading_point_id", "loading_point__lat", "loading_point__lng", "budget_rate",
        "rate_unit", "cargo_name", "date_from", "date_to", "trip_t", "_planned", "_allocated",
    )[:MAP_LIMIT + 1])
    truncated = len(rows) > MAP_LIMIT
    rows = rows[:MAP_LIMIT]
    ids = [r["id"] for r in rows]
    mine = set(Offer.objects.filter(order_id__in=ids, carrier_id__in=access.company_ids(user),
                                    status=Offer.Status.PENDING).values_list("order_id", flat=True)) if ids else set()
    items = [{
        "id": r["id"],
        "number": r["number"],
        "point": r["loading_point_id"],
        "lat": float(r["loading_point__lat"]),
        "lng": float(r["loading_point__lng"]),
        "price": float(r["budget_rate"]) if r["budget_rate"] is not None else None,
        "unit": r["rate_unit"],
        "cargo": r["cargo_name"],
        "date_from": r["date_from"],
        "date_to": r["date_to"],
        "free": max(int(r["_planned"]) - int(r["_allocated"]), 0),
        "mine": r["id"] in mine,
    } for r in rows]
    return Response({"count": len(items), "truncated": truncated, "limit": MAP_LIMIT, "items": items,
                     "center": market_filters.center_info(request.query_params)})


def _point_info(p) -> dict:
    return {
        "kind_display": p.get_kind_display(),
        "settlement": p.settlement.full_label if p.settlement_id else "",
        "entrance_note": p.entrance_note,
        "maps_url": p.google_maps_url,
    }


def _customer_info(company, user) -> dict:
    """Замовник: рівень акредитації, історія на платформі й рейтинг за відгуками перевізників
    (рейтинг і відгуки — лише акредитованим перевізникам, як відгуки про перевізників для замовників)."""
    visible = can_see_customer_reviews(user, company)
    return {
        "accreditation": company.accreditation,
        "accreditation_display": company.get_accreditation_display(),
        "since": company.created_at.date() if company.created_at else None,
        "orders_completed": Order.objects.filter(customer=company, status=Order.Status.COMPLETED).count(),
        "trips_delivered": Trip.objects.filter(allocation__order__customer=company,
                                               status=Trip.Status.DELIVERED).count(),
        "rating": customer_rating(company.id) if visible else None,
        "reviews_visible": visible,
    }


@api_view(["GET"])
def market_detail(request, pk):
    """Деталі угоди для панелі на карті: те саме, що рядок списку, плюс точки з примітками, відстань
    по прямій і дорогами (якщо підключено сервіс маршрутів), посилання на маршрут у Google Maps і відомості
    про замовника."""
    order = get_object_or_404(
        market_services.orders_for(request.user, {}).select_related(
            "loading_point__settlement__parent__parent__parent", "unloading_point__settlement__parent__parent__parent",
        ),
        pk=pk,
    )
    prefetch_related_objects([order], bulk.ALLOCATIONS)
    ctx = {"request": request, "bulk": bulk.orders_context(request.user, [order], my_offers=True)}
    data = dict(s.MarketOrderSerializer(order, context=ctx).data)
    lp, up = order.loading_point, order.unloading_point
    road = road_route(lp, up)
    data.update({
        "notes": order.notes,
        "loading_info": _point_info(lp),
        "unloading_info": _point_info(up),
        "straight_km": round(distance_m(lp.lat, lp.lng, up.lat, up.lng) / 1000, 1),
        "road_km": float(road.km) if road else None,
        "road_path": road.path if road else [],
        "route_url": _route_url(lp, up),
        "customer_info": _customer_info(order.customer, request.user),
    })
    return Response(data)


# --- Збережені пошуки (розрив 7) -------------------------------------------------------------

def _search_data(search: SavedSearch, user) -> dict:
    return {
        "id": search.id,
        "name": search.name,
        "params": search.params,
        "labels": market_filters.labels(search.params),
        "summary": market_filters.describe(search.params),
        "notify": search.notify,
        "open_now": market_services.orders_for(user, search.params).count(),
        "center": market_filters.center_info(search.params),
        "created_at": search.created_at,
    }


def _carrier(user):
    company = access.companies(user).filter(is_carrier=True).order_by("name").first()
    if company is None:
        raise PermissionDenied("Збережені пошуки замовлень — для перевізників.")
    return company


@api_view(["GET", "POST"])
def market_searches(request):
    """GET — мої збережені пошуки; POST {name, params, notify} — зберегти поточні фільтри."""
    user = request.user
    company = _carrier(user)
    if request.method == "GET":
        searches = SavedSearch.objects.filter(user=user, company=company)
        return Response([_search_data(x, user) for x in searches])
    access.require_writable(user)
    if SavedSearch.objects.filter(user=user, company=company).count() >= market_services.MAX_SEARCHES_PER_USER:
        return Response({"detail": f"Можна зберегти до {market_services.MAX_SEARCHES_PER_USER} пошуків. "
                                   "Видаліть непотрібний."}, status=status.HTTP_400_BAD_REQUEST)
    params = market_filters.clean(request.data.get("params") or {})
    name = str(request.data.get("name") or "").strip()[:100] or market_filters.describe(params)[:100]
    with transaction.atomic():
        search = SavedSearch.objects.create(user=user, company=company, name=name, params=params,
                                            notify=bool(request.data.get("notify", True)))
    return Response(_search_data(search, user), status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
def market_search(request, pk):
    """PATCH {notify, name} — увімкнути чи вимкнути сповіщення, перейменувати; DELETE — видалити.
    Свій пошук бачить і змінює лише його власник."""
    access.require_writable(request.user)
    search = get_object_or_404(SavedSearch.objects.filter(user=request.user), pk=pk)
    if request.method == "DELETE":
        search.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    if "notify" in request.data:
        search.notify = bool(request.data.get("notify"))
    if str(request.data.get("name") or "").strip():
        search.name = str(request.data["name"]).strip()[:100]
    search.save(update_fields=["notify", "name"])
    return Response(_search_data(search, request.user))
