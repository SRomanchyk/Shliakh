"""Мобільна сторінка водія (Д-1…Д-4) і запрошення водія з кабінету перевізника.

Водій не має облікового запису: він входить за особистим посиланням /d/<токен>.
Токен — єдиний ключ, тому сесія Django тут не потрібна. Водій бачить і змінює лише свої рейси.
"""

from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts import throttle
from fleet.models import DriverAccess
from tracking.models import Position
from tracking.services import estimate_eta, record_position
from trips import services as trip_services
from trips.models import Trip, TripEvent

from . import access
from .actions import parse_weight, validation_errors

ACTIVE = [Trip.Status.PLANNED, Trip.Status.LOADING, Trip.Status.IN_TRANSIT, Trip.Status.UNLOADING]
PHOTO_MAX_MB = 10


def _access(token: str, request=None) -> DriverAccess:
    # Захист від перебору посилань: до 20 недійсних з однієї IP за 15 хв, далі 429.
    ip = throttle.by_ip(request) if request is not None else None
    if ip:
        throttle.ensure_allowed((throttle.DRIVER_TOKEN_IP, ip))
    acc = DriverAccess.find(token)
    if acc is None:
        if ip:
            throttle.DRIVER_TOKEN_IP.fail(ip)
        raise Http404("Посилання недійсне або відкликане. Попросіть диспетчера надіслати нове.")
    acc.last_seen_at = timezone.now()
    acc.save(update_fields=["last_seen_at"])
    return acc


def _point(p):
    return {
        "name": p.name, "address": p.address, "lat": p.lat, "lng": p.lng, "hours": p.hours,
        "entrance_note": p.entrance_note, "contact_name": p.contact_name, "contact_phone": p.contact_phone,
        "queue_required": p.queue_required,
    }


def _trip(t: Trip) -> dict:
    o = t.order
    eta = estimate_eta(t) if t.status == Trip.Status.IN_TRANSIT else t.eta_unloading_at
    return {
        "id": t.id, "ttn_number": t.ttn_number, "date": t.date, "status": t.status,
        "status_display": t.get_status_display(), "cargo": o.cargo_name, "planned_t": t.planned_t,
        "loaded_t": t.loaded_t, "unloaded_t": t.unloaded_t, "tractor": t.tractor.plate,
        "trailer": t.trailer.plate if t.trailer else None, "from": _point(o.loading_point),
        "to": _point(o.unloading_point), "eta": eta, "distance_km": o.distance_km,
        "customer": str(o.customer), "consignee": str(o.consignee),
        "signed_driver_at": t.signed_driver_at, "ttn_fixed": t.ttn_data is not None,
    }


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_home(request, token):
    """Д-1. Мої рейси: поточні й заплановані, плюс кілька останніх виконаних."""
    acc = _access(token, request)
    qs = Trip.objects.filter(driver=acc.driver).select_related(
        "allocation__order__loading_point", "allocation__order__unloading_point",
        "allocation__order__customer", "allocation__order__consignee", "tractor", "trailer",
    )
    current = qs.filter(status__in=ACTIVE).order_by("date", "seq")
    recent = qs.filter(status=Trip.Status.DELIVERED).order_by("-delivered_at")[:5]
    d = acc.driver
    return Response({
        "driver": {"name": d.full_name, "carrier": str(d.carrier), "carrier_phone": d.carrier.phone},
        "trips": [_trip(t) for t in current],
        "recent": [_trip(t) for t in recent],
    })


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@parser_classes([JSONParser, MultiPartParser])
@validation_errors
def driver_step(request, token, pk, step):
    """Д-2…Д-4. Кнопки водія. Перехід між статусами перевіряють функції trips/services.py."""
    acc = _access(token, request)
    trip = get_object_or_404(Trip.objects.filter(driver=acc.driver), pk=pk)
    data = request.data

    if step == "arrive_loading":
        trip_services.arrive_loading(trip)
    elif step == "load":
        trip_services.load(trip, parse_weight(data.get("weight")), (data.get("ticket") or "").strip()[:30])
    elif step == "arrive_unloading":
        trip_services.arrive_unloading(trip)
    elif step == "deliver":
        trip_services.deliver(trip, parse_weight(data.get("weight")), (data.get("ticket") or "").strip()[:30])
    elif step == "sign":
        trip_services.sign_ttn(trip, "driver")  # Д-5: Дія.Підпис підключимо пізніше
    elif step == "delay":
        minutes = int(data.get("minutes") or 0)
        if not 5 <= minutes <= 24 * 60:
            raise ValidationError("Затримка — від 5 хвилин до доби.")
        trip_services.report_delay(trip, minutes, (data.get("reason") or "").strip()[:200] or "Затримка")
    elif step == "position":
        try:
            # Телефон дає 15+ знаків після коми; у базі — 6 (точність ~10 см)
            lat, lng = round(float(data.get("lat")), 6), round(float(data.get("lng")), 6)
        except (TypeError, ValueError):
            raise ValidationError("Немає координат.")
        speed = data.get("speed_kmh")
        record_position(trip, lat, lng, speed_kmh=round(float(speed)) if speed not in (None, "") else None,
                        source=Position.Source.APP)
        return Response({"ok": True})
    elif step == "photo":
        photo = request.FILES.get("photo")
        if not photo:
            raise ValidationError("Оберіть фото.")
        if not (photo.content_type or "").startswith("image/"):
            raise ValidationError("Потрібне зображення (фото талону, пломби чи вантажу).")
        if photo.size > PHOTO_MAX_MB * 1024 * 1024:
            raise ValidationError(f"Фото більше {PHOTO_MAX_MB} МБ.")
        TripEvent.objects.create(
            trip=trip, kind=TripEvent.Kind.PHOTO, at=timezone.now(), photo=photo,
            note=(data.get("note") or "Фото").strip()[:300],
        )
    else:
        return Response({"detail": "Невідома дія."}, status=status.HTTP_404_NOT_FOUND)

    trip.refresh_from_db()
    return Response(_trip(trip))


# --- Кабінет перевізника: запрошення водія (А-3) -------------------------------------------

def _own_driver(request, pk):
    return get_object_or_404(access.drivers(request.user), pk=pk)


@api_view(["POST"])
def invite_driver(request, pk):
    """Нове посилання для водія. Показується один раз; попереднє посилання перестає діяти."""
    driver = _own_driver(request, pk)
    if not driver.is_active:
        return Response({"detail": "Водій позначений як «не працює»."}, status=status.HTTP_400_BAD_REQUEST)
    token = DriverAccess.issue(driver, request.user)
    return Response({"path": f"/d/{token}", "driver": driver.full_name})


@api_view(["POST"])
def revoke_driver(request, pk):
    driver = _own_driver(request, pk)
    DriverAccess.objects.filter(driver=driver).update(is_active=False)
    return Response({"ok": True})

