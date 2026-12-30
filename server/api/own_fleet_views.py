"""Власний транспорт замовника (рішення 30.12.2026).

Компанія-замовник, що водночас перевізник, везе частину рейсів свого замовлення власним автопарком:
«Везти своїм транспортом» забирає вільні рейси з ринку, «Повернути на ринок» — віддає невикористані назад.
Далі рейси призначаються так само, як у перевізника (POST /api/trips/new/ з цією частиною розподілу).
Договору-заявки, рахунків, акта, резерву й плати платформи для таких рейсів немає. Бізнес-правила —
orders.services.take_own_trips / release_own_trips.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from audit.services import log
from companies import roles as perm
from notifications import events as notify
from orders import services as order_services
from orders.models import Allocation, Offer

from . import access
from .actions import _own_order, validation_errors


def _trips(data) -> int:
    raw = str(data.get("trips") or "").strip()
    if not raw.isdigit():
        raise ValidationError({"trips": ["Вкажіть кількість рейсів — ціле число від 1."]})
    return int(raw)


@api_view(["POST"])
@validation_errors
def take_own_trips(request, pk):
    """Замовник забирає частину вільних рейсів під власний транспорт. Посада — з правом на замовлення
    (керівник, логіст); компанія з однієї людини може все."""
    order = _own_order(request, pk, perm.ORDERS)
    access.require_writable(request.user)
    access.require_accreditation(order.customer)
    trips = _trips(request.data)
    with transaction.atomic():
        allocation, rejected = order_services.take_own_trips(order, trips)
        log(request.user, "own_trips_taken", allocation,
            f"Замовлення №{order.number}: {trips} рейс(ів) везе власний транспорт замовника "
            f"(разом своїм транспортом — {allocation.trips})", company=order.customer)
        for offer in Offer.objects.filter(pk__in=rejected).select_related("carrier", "order"):
            notify.offer_rejected_volume(offer, request.user)
    order.refresh_from_db()
    return Response({"ok": True, "allocation": allocation.id, "trips": allocation.trips,
                     "status": order.status, "free_trips": order.free_trips})


@api_view(["POST"])
@validation_errors
def release_own_trips(request, pk):
    """Повернути на ринок невикористані власні рейси (ще не заплановані)."""
    allocation = get_object_or_404(Allocation.objects.select_related("order"), pk=pk, own_fleet=True)
    order = _own_order(request, allocation.order_id, perm.ORDERS)
    access.require_writable(request.user)
    trips = _trips(request.data)
    with transaction.atomic():
        left = order_services.release_own_trips(allocation, trips)
        log(request.user, "own_trips_released", left or order,
            f"Замовлення №{order.number}: {trips} рейс(ів) власного транспорту повернуто на ринок",
            company=order.customer)
    order.refresh_from_db()
    return Response({"ok": True, "trips": left.trips if left else 0, "status": order.status,
                     "free_trips": order.free_trips})
