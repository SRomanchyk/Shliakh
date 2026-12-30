"""Запити на зміну рейсу з кабінету (ПС-21): список, подати, погодити, відхилити, відкликати.

Правила рейсу — у `trips/change_services.py`. Тут — ХТО діє:
- заміну машини чи водія подає перевізник рейсу (керівник, логіст, диспетчер — право «рейси»);
- скасування рейсу — замовник (керівник, логіст — право «скасувати рейс»);
- погоджує сторона, зазначена в запиті: замовник — керівник або логіст (право «приймати рішення»),
  перевізник — керівник або логіст (право «скасувати рейс»: ідеться про компенсацію, диспетчер сум не бачить);
- відкликає компанія-автор тим самим правом, що й подавала.
Компанія з однієї людини може все (companies/roles.py). Бачать запити всі учасники рейсу;
суму компенсації — лише ті, хто бачить ціну фрахту.

Переадресація й переїзд (задача 2.6): подає замовник (керівник, логіст — право «приймати рішення»);
погоджує перевізник: з доплатою — керівник або логіст, без доплати — й диспетчер (ПС-6); свою доплату
один раз пропонує керівник або логіст перевізника, тоді погоджує замовник. Додаткову угоду підписують
замовник і перевізник правом «підпис» (логіст — лише з правом підпису). Суми доплати — лише тим, хто
бачить ціну фрахту; диспетчер бачить запит без сум.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from companies import roles as perm
from companies.models import Company
from fleet.models import Tractor
from points.models import Point
from trips import change_services as changes
from trips import redirect_services as redirect
from trips.models import Trip, TripChangeRequest, TripRouteProposal

from . import access
from .actions import trip_roles, validation_errors

R = TripChangeRequest

CREATE_PERM = {R.Kind.CREW: perm.TRIPS, R.Kind.CANCEL: perm.TRIP_CANCEL,
               R.Kind.REDIRECT: perm.DECIDE, R.Kind.RELOCATE: perm.DECIDE}  # переадресація
CREATE_SIDE = {R.Kind.CREW: access.CARRIER, R.Kind.CANCEL: access.CUSTOMER,
               R.Kind.REDIRECT: access.CUSTOMER, R.Kind.RELOCATE: access.CUSTOMER}
APPROVE_PERM = {R.Side.CUSTOMER: perm.DECIDE, R.Side.CARRIER: perm.TRIP_CANCEL}


def approve_perm(req: TripChangeRequest) -> str:
    """Переадресацію без доплати перевізник може погодити й диспетчером (ПС-6); з доплатою — керівник чи логіст."""
    if req.is_route_change and req.approver_side == R.Side.CARRIER and not req.has_surcharge:
        return perm.TRIPS
    return APPROVE_PERM[req.approver_side]


def _person(u) -> str:
    if u is None:
        return ""
    return " ".join(p for p in (u.first_name, u.last_name) if p) or u.email


def _can_approve(user, req: TripChangeRequest, roles: set[str]) -> bool:
    if not req.is_pending or not req.approver_side:
        return False
    if req.approver_side not in roles:
        return False
    return access.can(user, approve_perm(req))


def _can_counter(user, req: TripChangeRequest, roles: set[str]) -> bool:
    return (req.is_pending and req.is_route_change and req.approver_side == R.Side.CARRIER
            and req.countered_at is None and access.CARRIER in roles
            and access.can(user, perm.TRIP_CANCEL) and access.sees_money(user))


def _addendum(req: TripChangeRequest, user, roles: set[str]) -> dict | None:
    if not req.addendum_number:
        return None
    side = _addendum_side(req, roles)
    return {"number": req.addendum_number, "customer_signed_at": req.addendum_customer_signed_at,
            "carrier_signed_at": req.addendum_carrier_signed_at, "signed": req.addendum_signed,
            "visible": bool(roles & {access.CUSTOMER, access.CARRIER}),
            "can_sign": side is not None and access.can(user, perm.SIGN) and access.blocked_company(user) is None}


def _addendum_side(req: TripChangeRequest, roles: set[str]) -> str | None:
    """Чия черга підписати додаткову угоду: своя сторона, якщо вона ще не підписала."""
    if access.CUSTOMER in roles and req.addendum_customer_signed_at is None:
        return "customer"
    if access.CARRIER in roles and req.addendum_carrier_signed_at is None:
        return "carrier"
    return None


def _point_brief(p) -> dict | None:
    return {"id": p.id, "name": p.name, "address": p.address, "lat": p.lat, "lng": p.lng} if p else None


def _route_fields(req: TripChangeRequest, user, roles: set[str], money: bool) -> dict:
    """Поля переадресації й переїзду. Суми — лише тим, хто бачить ціну фрахту."""
    if not req.is_route_change:
        return {}
    return {
        "stage": req.stage, "stage_display": req.get_stage_display() if req.stage else "",
        "new_point": _point_brief(req.new_point), "old_point": _point_brief(req.old_point),
        "new_consignee": str(req.new_consignee) if req.new_consignee_id else "",
        "point_note": req.point_note, "extra_km": req.extra_km,
        "has_surcharge": req.has_surcharge,
        "surcharge_unit": req.surcharge_unit,
        "surcharge_unit_display": req.get_surcharge_unit_display() if req.surcharge_unit else "",
        "surcharge_rate": req.surcharge_rate if money else None,
        "surcharge_amount": req.surcharge_amount if money else None,
        "proposed_rate": req.proposed_rate if money else None,
        "countered_at": req.countered_at, "countered_by": _person(req.countered_by),
        "idle_hours": req.idle_hours, "idle_amount": req.idle_amount if money else None,
        "addendum": _addendum(req, user, roles),
        "driver_seen_at": req.driver_seen_at if access.CARRIER in roles else None,
        "can_counter": _can_counter(user, req, roles),
    }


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
        **_route_fields(req, user, roles, money),  # переадресація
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
    reqs = list(trip.change_requests.select_related("requested_company", "requested_by", "decided_by",
                                                     "new_point", "old_point", "new_consignee", "countered_by"))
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
        **_route_state(user, trip, roles, pending, writable),  # переадресація
        **_proposal_state(user, trip, roles, writable),  # переадресація: пропозиції складу
    }
    if can_cancel:
        comp = changes.cancel_compensation(trip)
        data["cancel_preview"] = {**comp, "amount": comp["amount"] if money else None}
    return data


def _route_state(user, trip: Trip, roles: set[str], pending: set[str], writable: bool) -> dict:
    """Чи може замовник подати переадресацію чи переїзд і з чого обирати (довідник — catalog/parties)."""
    can = (writable and access.CUSTOMER in roles and access.can(user, perm.DECIDE)
           and trip.status in redirect.ROUTE_STATUSES and not (pending & set(R.ROUTE_KINDS)))
    loading_ok = trip.status in redirect.LOADING_STATUSES and trip.departed_loading_at is None
    return {
        "can_request_route": can,
        "route": {
            "loading_allowed": loading_ok,
            "loading_point": _point_brief(trip.cur_loading_point),
            "unloading_point": _point_brief(trip.cur_unloading_point),
            "consignee": {"id": trip.cur_consignee_id, "title": str(trip.cur_consignee)},
            "answer_minutes": int(redirect.answer_window(trip).total_seconds() // 60),
            "rate_unit": trip.order.rate_unit,
            "tonnes": redirect.surcharge_tonnes(trip),
        } if can else None,
    }


# --- переадресація: пропозиції складу (розділ 2.2) ------------------------------------------------
# Одержувач чи відправник (не замовник рейсу) пропонує замовнику змінити маршрут — правом «рейси»
# (керівник, логіст, диспетчер складу). Замовник бачить відкриті пропозиції й одним натиском відкриває
# форму «Змінити маршрут» з підставленими даними; автор бачить свої пропозиції та їхній стан.

def _proposal_side(trip: Trip, roles: set[str]) -> str | None:
    if access.CUSTOMER in roles:
        return None  # замовник подає запит перевізнику сам
    if access.CONSIGNEE in roles:
        return TripRouteProposal.Side.CONSIGNEE
    if access.SHIPPER in roles:
        return TripRouteProposal.Side.SHIPPER
    return None


def _proposal_brief(p: TripRouteProposal, user, roles: set[str]) -> dict:
    mode = "redirect" if p.kind == R.Kind.REDIRECT else f"relocate_{p.stage}"
    return {
        "id": p.id, "kind": p.kind, "kind_display": p.get_kind_display(), "stage": p.stage, "mode": mode,
        "company": str(p.company), "side_display": p.get_side_display(), "proposed_by": _person(p.proposed_by),
        "point": _point_brief(p.new_point),
        "consignee": {"id": p.new_consignee_id, "title": str(p.new_consignee)} if p.new_consignee_id else None,
        "reason": p.reason, "created_at": p.created_at, "state": p.state, "state_display": p.get_state_display(),
        "answered_at": p.answered_at, "answer_note": p.answer_note,
        "can_use": (p.is_open and access.CUSTOMER in roles and access.can(user, perm.DECIDE)
                    and access.blocked_company(user) is None),
    }


def _proposal_state(user, trip: Trip, roles: set[str], writable: bool) -> dict:
    ids = access.company_ids(user)
    qs = trip.route_proposals.select_related("company", "proposed_by", "new_point", "new_consignee")
    if access.CUSTOMER not in roles:
        qs = qs.filter(company_id__in=ids)  # склад бачить лише свої пропозиції
    side = _proposal_side(trip, roles)
    modes = redirect.proposal_modes(trip, side) if side else []
    can = bool(writable and side and modes and access.can(user, perm.TRIPS))
    return {
        "route_proposals": [_proposal_brief(p, user, roles) for p in qs],
        "can_propose_route": can,
        "propose": {
            "modes": modes, "side": side,
            "loading_point": _point_brief(trip.cur_loading_point),
            "unloading_point": _point_brief(trip.cur_unloading_point),
            "consignee": {"id": trip.cur_consignee_id, "title": str(trip.cur_consignee)},
        } if can else None,
    }


@api_view(["POST"])
@validation_errors
def propose_route(request, pk):
    """Склад пропонує замовнику змінити маршрут рейсу (сам запит перевізнику не створює)."""
    trip = _trip(request, pk)
    access.require_writable(request.user)
    roles = trip_roles(request.user, trip)
    side = _proposal_side(trip, roles)
    if side is None:
        raise PermissionDenied("Запропонувати зміну маршруту може відправник або одержувач рейсу; "
                               "замовник змінює маршрут сам.")
    access.require(request.user, perm.TRIPS)
    data = request.data
    point = Point.objects.filter(pk=_int(data.get("point"))).first()
    if point is None:
        raise DjangoValidationError("Оберіть точку з довідника.")
    consignee = None
    kind = str(data.get("kind") or "")
    if kind == R.Kind.REDIRECT:
        consignee = Company.objects.filter(pk=_int(data.get("consignee"))).first()
        if consignee is None:
            raise DjangoValidationError("Оберіть нового вантажоодержувача.")
    company_id = trip.cur_consignee_id if side == TripRouteProposal.Side.CONSIGNEE else trip.order.shipper_id
    redirect.propose_route(trip, Company.objects.get(pk=company_id), side, kind=kind,
                           stage=str(data.get("stage") or ""), point=point, reason=str(data.get("reason") or ""),
                           consignee=consignee, user=request.user)
    trip.refresh_from_db()
    return Response(_state(request, trip), status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def dismiss_proposal(request, pk):
    """Замовник відхиляє пропозицію складу."""
    proposal = get_object_or_404(
        TripRouteProposal.objects.filter(trip__in=access.trips(request.user)).select_related("trip"), pk=pk,
    )
    trip = proposal.trip
    access.require_writable(request.user)
    if access.CUSTOMER not in trip_roles(request.user, trip):
        raise PermissionDenied("Рішення щодо пропозиції ухвалює замовник рейсу.")
    access.require(request.user, perm.DECIDE)
    redirect.dismiss_proposal(proposal, request.user, str(request.data.get("note") or ""))
    trip.refresh_from_db()
    return Response(_state(request, trip))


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
        raise PermissionDenied({R.Kind.CREW: "Заміну машини чи водія подає перевізник рейсу.",
                                R.Kind.CANCEL: "Скасувати рейс може лише замовник."}.get(
            kind, "Переадресацію чи переїзд подає замовник рейсу: він сторона договору з перевізником."))
    access.require(request.user, CREATE_PERM[kind])
    reason = str(request.data.get("reason") or "")
    if kind in R.ROUTE_KINDS:  # переадресація й переїзд
        _create_route(request, trip, kind, reason)
    elif kind == R.Kind.CREW:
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
    if action == "counter":  # переадресація: зустрічна доплата перевізника
        if req.approver_side != R.Side.CARRIER or access.CARRIER not in roles:
            raise PermissionDenied("Свою доплату пропонує перевізник рейсу.")
        access.require(request.user, perm.TRIP_CANCEL)
        access.require(request.user, perm.MONEY)
        redirect.counter_offer(req, request.data.get("surcharge_rate"), str(request.data.get("surcharge_unit") or ""),
                               user=request.user, note=note)
    elif action == "sign-addendum":  # переадресація: підпис додаткової угоди
        side = _addendum_side(req, roles)
        if side is None:
            raise PermissionDenied("Додаткову угоду підписують замовник і перевізник рейсу — кожен один раз.")
        access.require(request.user, perm.SIGN)
        redirect.sign_addendum(req, side, request.user)
    elif action in ("approve", "reject"):
        if not req.approver_side or req.approver_side not in roles:
            raise PermissionDenied("Відповідає на запит інша сторона рейсу.")
        # переадресація без доплати — й диспетчер; з доплатою — керівник чи логіст (ПС-6)
        access.require(request.user, approve_perm(req))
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


# --- Переадресація й переїзд (задача 2.6) ------------------------------------------------------

def _int(value) -> int:
    return int(value) if str(value or "").isdigit() else 0


def _create_route(request, trip: Trip, kind: str, reason: str) -> None:
    data = request.data
    point = Point.objects.filter(pk=_int(data.get("point"))).first()
    if point is None:
        raise DjangoValidationError("Оберіть нову точку з довідника.")
    consignee = None
    if kind == R.Kind.REDIRECT:
        consignee = Company.objects.filter(pk=_int(data.get("consignee"))).first()
        if consignee is None:
            raise DjangoValidationError("Оберіть нового вантажоодержувача.")
    # переадресація: запит за пропозицією складу — пропозиція позначається «надіслано перевізнику»
    proposal = None
    if data.get("proposal"):
        proposal = get_object_or_404(TripRouteProposal.objects.filter(trip=trip), pk=_int(data.get("proposal")))
    with transaction.atomic():
        req = redirect.request_route_change(
            trip, trip.order.customer, kind=kind, stage=str(data.get("stage") or ""), point=point, reason=reason,
            consignee=consignee, surcharge_unit=str(data.get("surcharge_unit") or ""),
            surcharge_rate=data.get("surcharge_rate"), extra_km=data.get("extra_km"),
            point_note=str(data.get("point_note") or ""), user=request.user,
        )
        if proposal is not None:
            redirect.use_proposal(proposal, req, request.user)


@api_view(["GET"])
def addendum(request, pk):
    """Додаткова угода до договору-заявки (дані для документа). Бачать лише замовник і перевізник рейсу;
    суми — лише посади, що бачать суми (диспетчер — без сум, як і договір-заявку)."""
    req = get_object_or_404(
        R.objects.filter(trip__in=access.trips(request.user)).exclude(addendum_number="")
        .select_related("trip__allocation__order__customer", "trip__allocation__carrier", "new_point", "old_point",
                        "new_consignee", "old_consignee"),
        pk=pk,
    )
    trip = req.trip
    roles = trip_roles(request.user, trip)
    if not roles & {access.CUSTOMER, access.CARRIER}:
        return Response({"detail": "Додаткову угоду бачать лише замовник і перевізник."},
                        status=status.HTTP_404_NOT_FOUND)
    a, o = trip.allocation, trip.order
    money = access.sees_freight_price(request.user, o, a)
    party = lambda c: {  # noqa: E731
        "title": str(c), "code": c.code, "address": c.legal_address, "iban": c.iban, "bank": c.bank_name,
        "vat": c.vat_number if c.is_vat_payer else "", "phone": c.phone, "email": c.email,
    }
    return Response({
        "id": req.id, "trip_id": trip.id, "order_id": o.id, "allocation_id": a.id,
        "number": req.addendum_number, "contract_number": a.contract_number, "contract_date": a.created_at,
        "date": req.applied_at, "kind": req.kind, "kind_display": req.get_kind_display(),
        "stage": req.stage, "ttn_number": trip.ttn_number, "after_loading": req.after_loading,
        "customer": party(o.customer), "carrier": party(a.carrier), "changes": req.changes, "reason": req.reason,
        "point_note": req.point_note, "extra_km": req.extra_km,
        "surcharge_unit": req.surcharge_unit,
        "surcharge_unit_display": req.get_surcharge_unit_display() if req.surcharge_unit else "",
        "surcharge_rate": req.surcharge_rate if money else None,
        "surcharge_amount": req.surcharge_amount if money else None,
        "tonnes": redirect.surcharge_tonnes(trip),
        # хвиля 4: умова для доплати за тонну — показується всім, хто бачить угоду (і без сум)
        "surcharge_terms": redirect.surcharge_terms(req.surcharge_unit),
        "idle_hours": req.idle_hours, "idle_amount": req.idle_amount if money else None,
        "sees_money": money,
        "customer_signed_at": req.addendum_customer_signed_at, "carrier_signed_at": req.addendum_carrier_signed_at,
        "can_sign": _addendum(req, request.user, roles)["can_sign"],
    })
