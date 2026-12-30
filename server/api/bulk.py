"""Дані для сторінки списку одним-двома запитами замість запиту на кожен рядок (N+1).

Серіалізатори беруть готове з context["bulk"], а якщо його немає (картка, старі виклики) —
рахують, як і раніше, для одного запису. Правила доступу не змінюються: ролі рахуються тими
самими умовами, що й `access.roles_in_order`, лише пачкою.
"""

from decimal import Decimal

from django.db.models import Avg, Count, Prefetch, Q, Sum

from orders.models import Allocation, Offer
from tracking.models import Position
from tracking.services import VISIBLE
from trips.models import Review, Trip

from . import access

SITE_SIDE = {access.CUSTOMER, access.SHIPPER, access.CONSIGNEE}


def ratings(carrier_ids) -> dict[int, dict]:
    """Рейтинги перевізників (як trips.models.carrier_rating) одним запитом."""
    ids = set(carrier_ids)
    out = {i: {"average": None, "count": 0} for i in ids}
    if not ids:
        return out
    rows = Review.objects.filter(carrier_id__in=ids).values("carrier_id").annotate(
        avg=Avg("rating"), n=Count("id"),
    )
    for r in rows:
        out[r["carrier_id"]] = {"average": round(float(r["avg"]), 1) if r["avg"] is not None else None,
                                "count": r["n"]}
    return out


# --- Рейси ---------------------------------------------------------------------------------

def latest_positions(trips) -> dict[int, Position]:
    """Остання GPS-точка кожного рейсу, що зараз на карті (DISTINCT ON у PostgreSQL)."""
    ids = [t.id for t in trips if t.status in VISIBLE]
    if not ids:
        return {}
    qs = Position.objects.filter(trip_id__in=ids).order_by("trip_id", "-at").distinct("trip_id")
    return {p.trip_id: p for p in qs}


def pending_changes(trips) -> dict[int, int]:
    """Скільки запитів на зміну чекає відповіді в кожному рейсі (бейдж у списку)."""
    from trips.models import TripChangeRequest

    ids = [t.id for t in trips]
    rows = (TripChangeRequest.objects.filter(trip_id__in=ids, state=TripChangeRequest.State.PENDING)
            .values("trip_id").annotate(n=Count("id")))
    return {r["trip_id"]: r["n"] for r in rows}


def trips_context(trips) -> dict:
    return {"positions": latest_positions(trips), "pending_changes": pending_changes(trips)}


# --- Замовлення ----------------------------------------------------------------------------

ALLOCATIONS = Prefetch("allocations", queryset=Allocation.objects.select_related("carrier"))


def warm_order_roles(user, orders) -> None:
    """Заповнює запам'ятовування `access.roles_in_order` для сторінки замовлень з уже
    підвантаженими allocations — без окремого запиту на кожне замовлення."""
    cache = getattr(user, "_shliakh_order_roles", None)
    if cache is None:
        cache = user._shliakh_order_roles = {}
    ids = access.company_ids(user)
    for o in orders:
        if o.pk in cache:
            continue
        roles = set()
        if o.customer_id in ids:
            roles.add(access.CUSTOMER)
        if o.shipper_id in ids:
            roles.add(access.SHIPPER)
        if o.consignee_id in ids:
            roles.add(access.CONSIGNEE)
        if any(a.carrier_id in ids for a in o.allocations.all()):
            roles.add(access.CARRIER)
        cache[o.pk] = roles


def progress(order_ids) -> dict[int, dict]:
    """Прогрес замовлень (як trips.models.order_progress) одним запитом; percent — у серіалізаторі."""
    S = Trip.Status
    rows = (
        Trip.objects.filter(allocation__order_id__in=order_ids).exclude(status=S.CANCELLED)
        .values("allocation__order_id")
        .annotate(
            delivered_t=Sum("unloaded_t", filter=Q(status=S.DELIVERED)),
            delivered_trips=Count("id", filter=Q(status=S.DELIVERED)),
            active_trips=Count("id", filter=Q(status__in=Trip.ACTIVE)),
            planned_trips=Count("id", filter=Q(status=S.PLANNED)),
        )
    )
    return {r.pop("allocation__order_id"): r for r in rows}


def order_progress_from(order, row: dict | None) -> dict:
    row = row or {}
    delivered_t = row.get("delivered_t") or Decimal(0)
    return {
        "delivered_t": delivered_t,
        "delivered_trips": row.get("delivered_trips", 0),
        "active_trips": row.get("active_trips", 0),
        "planned_trips": row.get("planned_trips", 0),
        "percent": int(delivered_t * 100 / order.total_t) if order.total_t else 0,
    }


def orders_context(user, orders, *, my_offers: bool = False) -> dict:
    """Для сторінки замовлень, у яких уже підвантажено allocations (ALLOCATIONS)."""
    warm_order_roles(user, orders)
    ids = access.company_ids(user)
    ctx = {"progress": progress([o.id for o in orders]), "carriers": {}, "allocated": {}}
    for o in orders:
        allocs = list(o.allocations.all())
        ctx["allocated"][o.id] = sum(a.trips for a in allocs)
        roles = access.roles_in_order(user, o)  # уже з пам'яті
        visible = allocs if roles & SITE_SIDE else [a for a in allocs if a.carrier_id in ids]
        ctx["carriers"][o.id] = [a.carrier_label for a in visible]  # власний транспорт — з позначкою
    if my_offers:
        offers = {}
        for f in Offer.objects.filter(order__in=orders, carrier_id__in=ids).select_related("carrier"):
            offers.setdefault(f.order_id, []).append(f)
        ctx["my_offers"] = offers
        ctx["ratings"] = ratings({f.carrier_id for fs in offers.values() for f in fs})
        # карта: координати й відгуки — рейтинг замовника в «Доступних замовленнях» (акредитованим перевізникам)
        from trips.models import customer_ratings
        from .customer_review_views import can_see_customer_reviews
        if orders and can_see_customer_reviews(user, orders[0].customer):
            ctx["customer_ratings"] = customer_ratings({o.customer_id for o in orders})
        else:
            ctx["customer_ratings"] = {}
    return ctx
