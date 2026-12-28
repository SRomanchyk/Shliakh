"""Спори за рейсом (ОП-3): учасник рейсу відкриває спір із кабінету.

Рішення ухвалює оператор платформи в адмінці (trips/admin.py). Тут — лише перевірка, ХТО
відкриває: замовник, перевізник, вантажовідправник або вантажоодержувач саме цього рейсу.
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from companies import roles as perm
from notifications import events as notify
from trips import services as trip_services

from . import access, serializers as s
from .actions import trip_roles, validation_errors

# Якщо компанія має в рейсі кілька ролей (замовник і водночас відправник) і не вказала, від
# імені якої відкриває спір, — береться перша за цим порядком.
ROLE_ORDER = [access.CUSTOMER, access.SHIPPER, access.CONSIGNEE, access.CARRIER]


@api_view(["POST"])
@validation_errors
def open_dispute(request, pk):
    trip = get_object_or_404(access.trips(request.user).select_related("allocation__order"), pk=pk)
    roles = trip_roles(request.user, trip)
    if not roles:
        raise PermissionDenied("Спір відкриває лише учасник рейсу.")
    access.require(request.user, perm.TRIPS)
    wanted = request.data.get("role")
    role = wanted if wanted in roles else next(r for r in ROLE_ORDER if r in roles)
    o = trip.order
    company = {
        access.CUSTOMER: o.customer, access.SHIPPER: o.shipper,
        access.CONSIGNEE: o.consignee, access.CARRIER: trip.allocation.carrier,
    }[role]
    with transaction.atomic():
        dispute = trip_services.open_dispute(
            trip, company, role, str(request.data.get("reason") or ""),
            str(request.data.get("description") or ""), request.user,
        )
        notify.dispute_opened(dispute, request.user)
    trip.refresh_from_db()
    return Response(s.TripDetailSerializer(trip, context={"request": request}).data)
