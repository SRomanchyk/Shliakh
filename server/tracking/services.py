"""Запис GPS-точок і розрахунок часу прибуття (ETA).

ETA поки рахуємо просто: відстань по прямій до пункту розвантаження × коефіцієнт
звивистості доріг / середня швидкість вантажівки. Пізніше — маршрутизатор
(OSRM чи Google Directions) і реальні швидкості з історії рейсів.
"""

import datetime
import math
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from trips.models import Trip, TripEvent

from .models import Position, ShareLink

ROAD_FACTOR = 1.25        # дороги довші за пряму приблизно на чверть
TRUCK_SPEED_KMH = 62      # середня швидкість зернової вантажівки з урахуванням населених пунктів
# Статуси, в яких машину видно на карті (від виїзду на рейс до вивантаження)
VISIBLE = [Trip.Status.LOADING, Trip.Status.IN_TRANSIT, Trip.Status.UNLOADING]


def distance_km(lat1, lng1, lat2, lng2) -> float:
    """Відстань по поверхні Землі (формула гаверсинусів)."""
    r = 6371.0
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lng2) - float(lng1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def last_position(trip: Trip):
    return trip.positions.order_by("-at").first()


def estimate_eta(trip: Trip, position=None):
    """Очікуваний час прибуття на вивантаження від останньої GPS-точки."""
    position = position or last_position(trip)
    if position is None:
        return trip.eta_unloading_at
    up = trip.cur_unloading_point  # з урахуванням переадресації
    km = distance_km(position.lat, position.lng, up.lat, up.lng) * ROAD_FACTOR
    return position.at + datetime.timedelta(hours=km / TRUCK_SPEED_KMH)


def remaining_km(trip: Trip):
    position = last_position(trip)
    if position is None:
        return None
    up = trip.cur_unloading_point
    return round(distance_km(position.lat, position.lng, up.lat, up.lng) * ROAD_FACTOR)


def record_position(trip: Trip, lat, lng, at=None, speed_kmh=None, source=Position.Source.APP) -> Position:
    """Нова точка від застосунку водія чи трекера; оновлює ETA рейсу."""
    if trip.status not in VISIBLE:
        raise ValidationError("Геолокацію приймаємо лише під час рейсу: від прибуття на завантаження до вивантаження.")
    position = Position(trip=trip, lat=Decimal(str(lat)), lng=Decimal(str(lng)),
                        at=at or timezone.now(), speed_kmh=speed_kmh, source=source)
    position.full_clean()
    position.save()
    if trip.status == Trip.Status.IN_TRANSIT:
        trip.eta_unloading_at = estimate_eta(trip, position)
        trip.save(update_fields=["eta_unloading_at"])
    return position


def share_link(trip: Trip) -> ShareLink:
    link, _ = ShareLink.objects.get_or_create(trip=trip)
    return link


def public_snapshot(trip: Trip) -> dict:
    """Що бачить сторонній склад за посиланням: без телефонів і персональних даних водія."""
    o = trip.order
    lp, up = trip.cur_loading_point, trip.cur_unloading_point  # з урахуванням переїзду й переадресації
    visible = trip.status in VISIBLE
    positions = list(trip.positions.order_by("at").values_list("lat", "lng")) if visible else []
    eta = estimate_eta(trip) if trip.status == Trip.Status.IN_TRANSIT else trip.eta_unloading_at
    if trip.incident_since is not None and trip.status in VISIBLE:
        eta = None  # інцидент: час прибуття призупинено
    return {
        "ttn": trip.ttn_number,
        "status": trip.status,
        "status_label": trip.get_status_display(),
        "visible": visible,
        "cargo": f"{o.cargo_name}, {trip.loaded_t or trip.planned_t} т",
        "carrier": str(trip.carrier),
        "tractor": trip.tractor.plate,
        "trailer": trip.trailer.plate,
        "from": {"name": lp.name, "lat": float(lp.lat), "lng": float(lp.lng)},
        "to": {"name": up.name, "lat": float(up.lat), "lng": float(up.lng), "address": up.address},
        "track": [[float(a), float(b)] for a, b in positions],
        "eta": timezone.localtime(eta).strftime("%d.%m.%Y %H:%M") if eta else None,
        # Позначка без подробиць (у тексті бувають імена й подробиці ДТП): лише час початку
        "incident_since": timezone.localtime(trip.incident_since).strftime("%d.%m.%Y %H:%M")
        if trip.incident_since and trip.status in VISIBLE else None,
        "remaining_km": remaining_km(trip) if visible else None,
        "events": [
            {"at": timezone.localtime(e.at).strftime("%d.%m %H:%M"), "text": text}
            for e in trip.events.order_by("at") if (text := _public_event_text(e))
        ],
    }


def _public_event_text(event) -> str:
    """Подія для сторонньої людини за посиланням (аудит безпеки). Вільний текст водія чи диспетчера (причина
    затримки, опис інциденту, примітки, фото) туди не йде: у ньому бувають імена, телефони, подробиці ДТП.
    Статуси — як є (текст формує сервер), затримка — лише хвилини, інцидент — лише вид."""
    if event.kind == TripEvent.Kind.STATUS:
        return event.note or event.get_kind_display()
    if event.kind == TripEvent.Kind.DELAY:
        return f"Затримка ≈{event.delay_min} хв" if event.delay_min else "Затримка"
    if event.kind in TripEvent.INCIDENT_KINDS:
        return event.get_kind_display()
    return ""
