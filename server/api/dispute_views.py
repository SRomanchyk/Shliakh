"""Спори за рейсом (ОП-3, docs/exception-processes.md розділ 3) і позначка «Інцидент» з кабінету.

Спір — позначка рейсу, а не статус: рейс іде далі своїми кроками (рішення 29.12.2026).
Тут — лише перевірка, ХТО діє; правила й строки — у trips/services.py:
- відкрити — будь-який учасник рейсу (замовник, перевізник, відправник, одержувач);
- відповісти (згодна / не згодна) — друга сторона договору: перевізник або замовник;
- передати оператору раніше строку — сторони договору й ініціатор;
- прийняти чи заперечити рішення оператора — сторони договору.
Суми (вимога, рішення) стосуються грошей: їх вказують і погоджують посади, що бачать суми
(керівник, логіст); диспетчер сум не бачить (рішення 28.12.2026).
Рішення ухвалює оператор платформи в адмінці (trips/admin.py).
"""

import os

from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.decorators import api_view, parser_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from companies import roles as perm
from notifications import events as notify
from trips import services as trip_services
from trips.models import Dispute, DisputeAttachment

from . import access, serializers as s
from .actions import trip_roles, validation_errors
from .media_views import serve_file

# Якщо компанія має в рейсі кілька ролей (замовник і водночас відправник) і не вказала, від
# імені якої відкриває спір, — береться перша за цим порядком.
ROLE_ORDER = [access.CUSTOMER, access.SHIPPER, access.CONSIGNEE, access.CARRIER]

# Докази: фото, скани (PDF), таблиці лабораторії. Інші типи (HTML, SVG, програми) не приймаємо.
EVIDENCE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".pdf", ".doc", ".docx",
                       ".xls", ".xlsx", ".txt"}
EVIDENCE_MAX_FILES = 10


def evidence_files(request) -> list:
    files = request.FILES.getlist("files") if hasattr(request, "FILES") else []
    if len(files) > EVIDENCE_MAX_FILES:
        raise ValidationError(f"Не більше {EVIDENCE_MAX_FILES} файлів за раз.")
    for f in files:
        ext = os.path.splitext(f.name or "")[1].lower()
        if ext not in EVIDENCE_EXTENSIONS:
            raise ValidationError(f"Файл «{f.name}»: підходять фото, PDF, Word, Excel або текст.")
        if f.size > DisputeAttachment.MAX_MB * 1024 * 1024:
            raise ValidationError(f"Файл «{f.name}» більший за {DisputeAttachment.MAX_MB} МБ.")
    return files


def _company_for(trip, role):
    o = trip.order
    return {
        access.CUSTOMER: o.customer, access.SHIPPER: o.shipper,
        access.CONSIGNEE: trip.cur_consignee, access.CARRIER: trip.allocation.carrier,
    }[role]


def _detail(request, trip):
    trip.refresh_from_db()
    return Response(s.TripDetailSerializer(trip, context={"request": request}).data)


@api_view(["POST"])
@parser_classes([JSONParser, MultiPartParser])
@validation_errors
def open_dispute(request, pk):
    trip = get_object_or_404(access.trips(request.user).select_related("allocation__order"), pk=pk)
    roles = trip_roles(request.user, trip)
    if not roles:
        raise PermissionDenied("Спір відкриває лише учасник рейсу.")
    if trip.own_fleet:  # власний транспорт: замовник і перевізник — одна компанія
        roles = roles & {access.SHIPPER, access.CONSIGNEE}
        if not roles:
            raise ValidationError("Свій транспорт: замовник і перевізник — одна компанія, спір між ними не "
                                  "відкривається.")
    access.require(request.user, perm.TRIPS)
    data = request.data
    wanted = data.get("role")
    role = wanted if wanted in roles else next(r for r in ROLE_ORDER if r in roles)
    claim = trip_services.parse_claim(data.get("claim_amount"))
    if claim is not None and not access.sees_money(request.user):
        raise PermissionDenied("Суму вимоги вказує керівник або логіст: диспетчер сум не бачить. Відкрийте спір "
                               "без суми — для простою й недостачі її порахує система.")
    files = evidence_files(request)
    company = _company_for(trip, role)
    with transaction.atomic():
        dispute = trip_services.open_dispute(
            trip, company, role, str(data.get("reason") or ""), str(data.get("description") or ""),
            request.user, claim_amount=claim, files=files,
        )
        notify.dispute_opened(dispute, request.user)
    return _detail(request, trip)


def _dispute(request, pk) -> Dispute:
    return get_object_or_404(
        Dispute.objects.filter(trip__in=access.trips(request.user)).select_related("trip__allocation__order"),
        pk=pk,
    )


def _contract_company(request, dispute: Dispute, wanted_role: str | None = None):
    """Компанія користувача як сторона договору цього рейсу (замовник або перевізник)."""
    roles = trip_roles(request.user, dispute.trip) & {access.CUSTOMER, access.CARRIER}
    if wanted_role in roles:
        roles = {wanted_role}
    if not roles:
        raise PermissionDenied("Цю дію роблять сторони договору: замовник або перевізник рейсу.")
    role = access.CUSTOMER if access.CUSTOMER in roles else access.CARRIER
    return _company_for(dispute.trip, role)


def _require_money_if_amount(user, dispute: Dispute):
    """Згода з сумою — рішення про гроші: лише посади, що бачать суми."""
    has_amount = bool(dispute.claim_amount) or bool(dispute.decision_amount)
    if has_amount and not access.sees_money(user):
        raise PermissionDenied("У спорі є сума: відповідає керівник або логіст (диспетчер сум не бачить).")


@api_view(["POST"])
@parser_classes([JSONParser, MultiPartParser])
@validation_errors
def respond_dispute(request, pk):
    """Друга сторона: {"agree": true} або {"agree": false, "text": "пояснення"} і, за бажання, файли."""
    access.require(request.user, perm.TRIPS)
    dispute = _dispute(request, pk)
    roles = trip_roles(request.user, dispute.trip)
    if dispute.respondent_role not in roles:
        raise PermissionDenied("Відповідає друга сторона договору.")
    _require_money_if_amount(request.user, dispute)
    agree = str(request.data.get("agree")).lower() in ("true", "1", "yes", "так")
    files = evidence_files(request)
    trip_services.respond_dispute(dispute, _company_for(dispute.trip, dispute.respondent_role), agree,
                                  str(request.data.get("text") or ""), request.user, files=files)
    return _detail(request, dispute.trip)


@api_view(["POST"])
@validation_errors
def escalate_dispute(request, pk):
    """Передати спір оператору, не чекаючи строку відповіді."""
    access.require(request.user, perm.TRIPS)
    dispute = _dispute(request, pk)
    roles = trip_roles(request.user, dispute.trip)
    if dispute.opened_role in roles:
        company = _company_for(dispute.trip, dispute.opened_role)
    else:
        company = _contract_company(request, dispute)
    trip_services.escalate_dispute(dispute, company, request.user)
    return _detail(request, dispute.trip)


@api_view(["POST"])
@validation_errors
def accept_dispute_decision(request, pk):
    access.require(request.user, perm.TRIPS)
    dispute = _dispute(request, pk)
    company = _contract_company(request, dispute, request.data.get("role"))
    _require_money_if_amount(request.user, dispute)
    trip_services.accept_decision(dispute, company, request.user)
    return _detail(request, dispute.trip)


@api_view(["POST"])
@validation_errors
def object_dispute_decision(request, pk):
    access.require(request.user, perm.TRIPS)
    dispute = _dispute(request, pk)
    company = _contract_company(request, dispute, request.data.get("role"))
    _require_money_if_amount(request.user, dispute)
    trip_services.object_decision(dispute, company, str(request.data.get("text") or ""), request.user)
    return _detail(request, dispute.trip)


@api_view(["GET"])
def dispute_file(request, pk):
    """Доказ у спорі — лише учасникам рейсу."""
    item = get_object_or_404(DisputeAttachment.objects.filter(dispute__trip__in=access.trips(request.user)), pk=pk)
    return serve_file(item.file)


# --- Інцидент ---------------------------------------------------------------------------------

@api_view(["POST"])
@validation_errors
def clear_incident(request, pk):
    """Диспетчер (логіст, керівник) перевізника знімає позначку «Інцидент»: {"note": "...", "eta": ISO}."""
    access.require_writable(request.user)
    access.require(request.user, perm.TRIPS)
    trip = get_object_or_404(access.trips(request.user).select_related("allocation__order"), pk=pk)
    if access.CARRIER not in trip_roles(request.user, trip):
        raise PermissionDenied("Позначку «Інцидент» знімає диспетчер перевізника.")
    eta = None
    raw = (request.data.get("eta") or "").strip() if isinstance(request.data.get("eta"), str) else None
    if raw:
        try:
            eta = parse_datetime(raw)
        except ValueError:
            eta = None
        if eta is None:
            raise ValidationError("Новий час прибуття — у форматі РРРР-ММ-ДД ГГ:ХХ.")
        if timezone.is_naive(eta):
            eta = timezone.make_aware(eta)
    with transaction.atomic():
        trip_services.clear_incident(trip, request.user, str(request.data.get("note") or "")[:200], eta)
        notify.incident_cleared(trip, request.user)
    return _detail(request, trip)
