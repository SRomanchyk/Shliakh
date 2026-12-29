"""Документи ТЗ у кабінетах (рішення 28.12.2026, «Документи на ТЗ»). Правила — fleet/doc_checks.py.

- GET  trips/<id>/fleet-docs/      — у картці рейсу: результат перевірки документів тягача, причепа й водія
  (без сканів), чи можна поскаржитися, і скарги, які бачить користувач (автор — свої; перевізник — без автора).
- POST trips/<id>/fleet-complaint/ — «Повідомити про невідповідність» (замовник, відправник, одержувач рейсу).
- GET  fleet-docs/                 — перевізнику в «Автопарку»: позначки до своїх записів і скарги (без автора).
- POST fleet-complaints/<id>/reply/ — відповідь перевізника на скаргу.
- GET  fleet-complaints/<id>/photo/ — фото зі скарги: автору й перевізнику.

Скани документів ТЗ віддає лише `write_views.fleet_scan` (перевізнику) і адмінка (оператору).
"""

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, parser_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from companies import roles as perm
from fleet import doc_checks
from fleet.models import FleetComplaint

from . import access
from .actions import validation_errors
from .driver_views import _check_photo
from .media_views import serve_file
from .photos import strip_metadata

R = FleetComplaint.Role
# Хто може скаржитися, у порядку вибору ролі, якщо компанія в рейсі в кількох ролях
COMPLAINANT_ROLES = [R.CUSTOMER, R.SHIPPER, R.CONSIGNEE]
SUBJECT_LABEL = {"tractor": "Тягач", "trailer": "Причіп", "driver": "Водій"}


def _complaint(c: FleetComplaint, user) -> dict:
    """Скарга для кабінету. Автора бачить лише сама компанія-автор (перевізник — ні)."""
    ids = access.company_ids(user)
    mine = c.company_id in ids
    return {
        "id": c.id, "subject": c.subject_kind, "subject_label": c.subject_label,
        "reason": c.reason, "reason_display": c.get_reason_display(), "note": c.note, "has_photo": bool(c.photo),
        "state": c.state, "state_display": c.get_state_display(), "is_active": c.is_active,
        "created_at": c.created_at, "carrier_reply": c.carrier_reply, "replied_at": c.replied_at,
        "decision_note": c.decision_note, "decided_at": c.decided_at,
        "trip": {"id": c.trip_id, "ttn_number": c.trip.ttn_number} if c.trip_id else None,
        "mine": mine, "author": {"company": str(c.company), "role_display": c.get_role_display()} if mine else None,
        "can_reply": c.is_active and c.carrier_id in ids and access.can(user, perm.FLEET),
    }


def _complainant_roles(user, trip) -> list[str]:
    roles = access.trip_roles(user, trip)
    return [r for r in COMPLAINANT_ROLES if r in roles]


@api_view(["GET"])
def trip_fleet_docs(request, pk):
    trip = get_object_or_404(access.trips(request.user).select_related(
        "allocation__order", "tractor", "trailer", "driver"), pk=pk)
    user = request.user
    ids = access.company_ids(user)
    subjects = [{"subject": kind, "label": f"{SUBJECT_LABEL[kind]} {obj}",
                 "status": doc_checks.public_status(obj)}
                for kind, obj in (("tractor", trip.tractor), ("trailer", trip.trailer), ("driver", trip.driver)) if obj]
    roles = _complainant_roles(user, trip)
    qs = FleetComplaint.objects.filter(trip=trip).select_related("company", "tractor", "trailer", "driver", "trip")
    if trip.allocation.carrier_id not in ids:
        qs = qs.filter(company_id__in=ids)  # інші бачать лише власні скарги
    return Response({
        "subjects": subjects,
        "can_complain": bool(roles) and access.can(user, perm.TRIPS) and access.blocked_company(user) is None,
        "reasons": [{"value": v, "label": label} for v, label in FleetComplaint.Reason.choices],
        "complaints": [_complaint(c, user) for c in qs],
    })


@api_view(["POST"])
@parser_classes([JSONParser, MultiPartParser, FormParser])
@validation_errors
def trip_fleet_complaint(request, pk):
    access.require_writable(request.user)
    access.require(request.user, perm.TRIPS)
    trip = get_object_or_404(access.trips(request.user).select_related(
        "allocation__order", "tractor", "trailer", "driver"), pk=pk)
    roles = _complainant_roles(request.user, trip)
    if not roles:
        raise PermissionDenied("Повідомити про невідповідність документів можуть замовник, вантажовідправник "
                               "і вантажоодержувач рейсу.")
    wanted = request.data.get("role")
    role = wanted if wanted in roles else roles[0]
    o = trip.order
    company = {R.CUSTOMER: o.customer, R.SHIPPER: o.shipper, R.CONSIGNEE: o.consignee}[role]
    access.require_not_blocked(company)
    photo = request.FILES.get("photo")
    if photo:
        _check_photo(photo)
        photo = strip_metadata(photo)  # GPS і модель телефона могли б видати автора перевізнику
    c = doc_checks.create_complaint(trip, str(request.data.get("subject") or ""), role, company,
                                    str(request.data.get("reason") or ""), str(request.data.get("note") or ""),
                                    photo=photo, user=request.user)
    return Response(_complaint(c, request.user), status=201)


@api_view(["GET"])
def carrier_fleet_docs(request):
    """«Автопарк»: позначки до кожного свого тягача, причепа й водія і скарги на них (без автора)."""
    user = request.user
    data = {}
    for key, scope in (("tractors", access.tractors), ("trailers", access.trailers), ("drivers", access.drivers)):
        data[key] = {str(obj.pk): doc_checks.carrier_review(obj) for obj in scope(user)}
    complaints = FleetComplaint.objects.filter(carrier_id__in=access.company_ids(user)) \
        .select_related("company", "tractor", "trailer", "driver", "trip").order_by("-created_at")[:100]
    data["complaints"] = sorted((_complaint(c, user) for c in complaints), key=lambda c: not c["is_active"])
    data["ai_status"] = doc_checks.scan_status_text()
    return Response(data)


def _carrier_complaint(user, pk) -> FleetComplaint:
    return get_object_or_404(FleetComplaint.objects.select_related("trip", "tractor", "trailer", "driver", "company"),
                             pk=pk, carrier_id__in=access.company_ids(user))


@api_view(["POST"])
@validation_errors
def reply_fleet_complaint(request, pk):
    access.require_writable(request.user)
    access.require(request.user, perm.FLEET)
    c = _carrier_complaint(request.user, pk)
    doc_checks.reply_complaint(c, str(request.data.get("text") or ""), request.user)
    return Response(_complaint(c, request.user))


@api_view(["GET"])
def fleet_complaint_photo(request, pk):
    ids = access.company_ids(request.user)
    c = FleetComplaint.objects.filter(pk=pk).first()
    if c is None or not (c.company_id in ids or c.carrier_id in ids):
        return Response({"detail": "Не знайдено."}, status=404)
    return serve_file(c.photo)

