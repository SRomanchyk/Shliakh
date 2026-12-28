"""Фінанси: замовник (З-5) — фрахт, комісія, резерви; перевізник (Р-4) — виплати й резерв.

Простій понад норму показується окремо: він не входить у резерв (резерв робиться до рейсу)
і доплачується замовником понад резерв за рахунком на фрахт, без комісії платформи."""

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from audit.services import log
from billing import services as billing
from notifications import events as notify
from trips.models import Trip

from . import access

TRIPS = Trip.objects.select_related(
    "allocation__order__customer", "allocation__carrier", "payment",
).order_by("-date", "-id")


def _row(trip: Trip, as_customer: bool) -> dict:
    a = billing.amounts(trip)
    code, paid_at = billing.status(trip)
    payment = billing.payment_of(trip)
    order = trip.allocation.order
    row = {
        "id": trip.id,
        "ttn_number": trip.ttn_number,
        "date": trip.date,
        "trip_status": trip.status,
        "trip_status_display": trip.get_status_display(),
        "order": {"id": order.id, "number": order.number},
        "partner": str(trip.allocation.carrier if as_customer else order.customer),
        "weight_t": a["weight_t"],
        "final": a["final"],
        "rate": trip.allocation.rate,
        "rate_suffix": order.rate_suffix,
        "freight": a["freight"],
        "idle": a["idle"],  # простій понад норму: доплата понад резерв
        "idle_hours": a["idle_hours"],
        "idle_final": a["idle_final"],
        "status": code,
        "status_display": billing.STATUS_DISPLAY[code],
        "reserved_at": payment.reserved_at if payment else None,
        "paid_at": paid_at,
    }
    if as_customer:  # комісію сплачує замовник; перевізнику вона ні до чого
        row |= {
            "commission": a["commission"],
            "percent": a["percent"],
            "total": a["total"],
            "reserved_amount": payment.reserved_amount if payment else None,
            "can_reserve": billing.can_reserve(trip),
        }
    return row


# Рейси, що не скасовані: їхній простій доплачується за рахунком на фрахт
LIVE = {billing.AWAITING, billing.RESERVED, billing.DISPUTE, billing.PAID}


def _sum(rows, key, statuses):
    return sum((r[key] for r in rows if r["status"] in statuses), Decimal(0))


@api_view(["GET"])
def finance(request):
    ids = access.company_ids(request.user)
    data = {"commission_percent": billing.current_percent(), "customer": None, "carrier": None}

    trips = [t for t in TRIPS.filter(allocation__order__customer_id__in=ids)
             if billing.status(t)[0] != billing.NOT_NEEDED]
    if trips:
        rows = [_row(t, True) for t in trips]
        data["customer"] = {"rows": rows, "totals": {
            "awaiting": _sum(rows, "total", {billing.AWAITING}),
            "reserved": _sum(rows, "reserved_amount", {billing.RESERVED, billing.DISPUTE}),  # спір: заморожено в резерві
            "paid": _sum(rows, "total", {billing.PAID}),
            "commission": _sum(rows, "commission", {billing.RESERVED, billing.DISPUTE, billing.PAID}),
            "idle": _sum(rows, "idle", LIVE),
        }}

    trips = [t for t in TRIPS.filter(allocation__carrier_id__in=ids)
             if billing.status(t)[0] != billing.NOT_NEEDED]
    if trips:
        rows = [_row(t, False) for t in trips]
        data["carrier"] = {"rows": rows, "totals": {
            "awaiting": _sum(rows, "freight", {billing.AWAITING}),
            "reserved": _sum(rows, "freight", {billing.RESERVED, billing.DISPUTE}),
            "paid": _sum(rows, "freight", {billing.PAID}),
            "idle": _sum(rows, "idle", LIVE),
        }}
    return Response(data)


@api_view(["POST"])
def reserve(request, pk):
    """Замовник резервує оплату рейсу (імітація банку; справжній ескроу — після договору з банком)."""
    access.require_writable(request.user)
    trip = get_object_or_404(
        Trip.objects.filter(allocation__order__customer_id__in=access.company_ids(request.user)), pk=pk,
    )
    try:
        with transaction.atomic():
            payment = billing.reserve(trip, request.user)
            log(request.user, "payment_reserved", trip,
                f"Зарезервовано оплату рейсу ТТН {trip.ttn_number}: {payment.reserved_amount} грн "
                f"(фрахт і комісія {payment.commission_percent} %)", company=trip.allocation.order.customer)
            notify.payment_reserved(trip, payment, billing.amounts(trip)["freight"], request.user)
    except DjangoValidationError as e:
        raise ValidationError({"detail": e.messages[0]}) from e
    trip = TRIPS.get(pk=pk)
    return Response(_row(trip, True))
