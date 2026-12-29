"""Запити на зміну рейсу з кабінету (ПС-21): список, подати, погодити, відхилити, відкликати.

Правила рейсу — у `trips/change_services.py`. Тут — ХТО діє:
- заміну машини чи водія подає перевізник рейсу (керівник, логіст, диспетчер — право «рейси»);
- скасування рейсу — замовник (керівник, логіст — право «скасувати рейс»);
- погоджує сторона, зазначена в запиті: замовник — керівник або логіст (право «приймати рішення»),
  перевізник — керівник або логіст (право «скасувати рейс»: ідеться про компенсацію, диспетчер сум не бачить);
- відкликає компанія-автор тим самим правом, що й подавала.
Компанія з однієї людини може все (companies/roles.py). Бачать запити всі учасники рейсу;
суму компенсації — лише ті, хто бачить ціну фрахту.
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from companies import roles as perm
from fleet.models import Tractor
from trips import change_services as changes
from trips.models import Trip, TripChangeRequest

from . import access
from .actions import trip_roles, validation_errors

R = TripChangeRequest

CREATE_PERM = {R.Kind.CREW: perm.TRIPS, R.Kind.CANCEL: perm.TRIP_CANCEL}
CREATE_SIDE = {R.Kind.CREW: access.CARRIER, R.Kind.CANCEL: access.CUSTOMER}
APPROVE_PERM = {R.Side.CUSTOMER: perm.DECIDE, R.Side.CARRIER: perm.TRIP_CANCEL}


def _person(u) -> str:
    if u is None:
        return ""
    return " ".join(p for p in (u.first_name, u.last_name) if p) or u.email


def _can_approve(user, req: TripChangeRequest, roles: set[str]) -> bool:
    if not req.is_pending or not req.approver_side:
        return False
    if req.approver_side not in roles:
        return False
    return access.can(user, APPROVE_PERM[req.approver_side])


def _can_withdraw(user, req: TripChangeRequest) -> bool:
    return (req.is_pending and req.requested_company_id in access.company_ids(user)
            and access.can(user, CREATE_PERM[req.kind]))


def serialize(req: TripChangeRequest, user, roles: set[str], money: bool) -> dict:
    return {
        "id": req.id, "kind": req.kind, "kind_display": req.get_kind_display(),
        "state": req.state, "state_display": req.get_state_display(),
        "requested_side": req.requested_side, "requested_side_display": req.get_requested_side_display(),
        "requested_company": str(req.requested_company), "requested_by": _person(req.requested_by),
        "approver_side": req.approver_side, "approver_side_display": req.get_approver_side_display(),
        "reason": req.reason, "changes": req.changes, "summary": req.summary(),
        "trip_status_display": Trip.Status(req.trip_status).label, "after_loading": req.after_loading,
        "lat": req.lat, "lng": req.lng,
        "deadline": req.deadline, "created_at": req.created_at, "decided_at": req.decided_at,
        "decided_by": _person(req.decided_by), "decision_note": req.decision_note, "applied_at": req.applied_at,
        "compensation_percent": req.compensation_percent,
        "compensation_amount": req.compensation_amount if money else None,
        "can_approve": _can_approve(user, req, roles), "can_withdraw": _can_withdraw(user, req),
    }


def _crew_options(trip: Trip) -> list[dict]:
    """Тягачі перевізника з причепом і водієм за прив'язками на день заміни — з чого обирати."""
    day = changes.crew_day(trip)
    order = trip.order
    result = []
    for t in Tractor.objects.filter(carrier_id=trip.allocation.carrier_id, is_active=True).order_by("plate"):
        trailer, driver = t.trailer_on(day), t.driver_on(day)
        result.append({
            "id": t.id, "plate": t.plate, "make_model": t.make_model, "current": t.pk == trip.tractor_id,
            "trailer": {"id": trailer.id, "plate": trailer.plate, "body": trailer.body,
                        "body_display": trailer.get_body_display(), "body_matches": trailer.body == order.body,
                        "current": trailer.pk == trip.trailer_id} if trailer else None,
            "driver": {"id": driver.id, "name": driver.full_name, "license_ok": driver.license_valid_to >= day,
                       "current": driver.pk == trip.driver_id} if driver else None,
        })
    return result


def _state(request, trip: Trip) -> dict:
    user = request.user
    roles = trip_roles(user, trip)
    money = access.sees_freight_price(user, trip.order, trip.allocation)
    reqs = list(trip.change_requests.select_related("requested_company", "requested_by", "decided_by"))
    pending = {r.kind for r in reqs if r.is_pending}
    writable = access.blocked_company(user) is None
    can_crew = (writable and access.CARRIER in roles and access.can(user, perm.TRIPS)
                and trip.status in changes.CREW_STATUSES and R.Kind.CREW not in pending)
    can_cancel = (writable and access.CUSTOMER in roles and access.can(user, perm.TRIP_CANCEL)
                  and trip.status in changes.CANCEL_STATUSES and R.Kind.CANCEL not in pending)
    data = {
        "items": [serialize(r, user, roles, money) for r in reqs],
        "can_request_crew": can_crew,
        "can_request_cancel": can_cancel,
        "crew_options": _crew_options(trip) if can_crew else [],
        "crew_after_loading": trip.ttn_data is not None,
        "order_body_display": trip.order.get_body_display(),
        "cancel_preview": None,
    }
    if can_cancel:
        comp = changes.cancel_compensation(trip)
        data["cancel_preview"] = {**comp, "amount": comp["amount"] if money else None}
    return data


def _trip(request, pk) -> Trip:
    return get_object_or_404(
        access.trips(request.user).select_related("allocation__order", "allocation__carrier"), pk=pk,
    )


@api_view(["GET", "POST"])
@validation_errors
def trip_changes(request, pk):
    trip = _trip(request, pk)
    changes.expire_overdue(trip)  # «ліниво»: протерміновані закриваються при відкритті
    if request.method == "GET":
        trip.refresh_from_db()
        return Response(_state(request, trip))

    access.require_writable(request.user)
    kind = request.data.get("kind")
    if kind not in R.ENABLED_KINDS:
        return Response({"detail": "Цей вид зміни поки недоступний."}, status=status.HTTP_400_BAD_REQUEST)
    roles = trip_roles(request.user, trip)
    if CREATE_SIDE[kind] not in roles:
        raise PermissionDenied("Заміну машини чи водія подає перевізник рейсу." if kind == R.Kind.CREW
                               else "Скасувати рейс може лише замовник.")
    access.require(request.user, CREATE_PERM[kind])
    reason = str(request.data.get("reason") or "")
    if kind == R.Kind.CREW:
        company = trip.allocation.carrier
        tractor = get_object_or_404(access.tractors(request.user), pk=request.data.get("tractor") or 0)
        trailer = driver = None
        if request.data.get("trailer"):
            trailer = get_object_or_404(access.trailers(request.user), pk=request.data.get("trailer"))
        if request.data.get("driver"):
            driver = get_object_or_404(access.drivers(request.user), pk=request.data.get("driver"))
        with transaction.atomic():
            changes.request_crew_change(trip, company, reason, tractor, trailer, driver, user=request.user)
    else:
        with transaction.atomic():
            changes.request_cancel(trip, trip.order.customer, reason, user=request.user)
    trip.refresh_from_db()
    return Response(_state(request, trip), status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def change_action(request, pk, action):
    req = get_object_or_404(R.objects.filter(trip__in=access.trips(request.user)).select_related("trip"), pk=pk)
    trip = req.trip
    access.require_writable(request.user)
    changes.expire_overdue(trip)
    req.refresh_from_db()
    roles = trip_roles(request.user, trip)
    note = str(request.data.get("note") or "")
    if action in ("approve", "reject"):
        if not req.approver_side or req.approver_side not in roles:
            raise PermissionDenied("Відповідає на запит інша сторона рейсу.")
        access.require(request.user, APPROVE_PERM[req.approver_side])
        if action == "approve":
            changes.approve(req, request.user, note)
        else:
            changes.reject(req, request.user, note)
    elif action == "withdraw":
        if req.requested_company_id not in access.company_ids(request.user):
            raise PermissionDenied("Відкликати запит може лише його автор.")
        access.require(request.user, CREATE_PERM[req.kind])
        changes.withdraw(req, request.user)
    else:
        return Response({"detail": "Невідома дія."}, status=status.HTTP_404_NOT_FOUND)
    trip.refresh_from_db()
    return Response(_state(request, trip))
