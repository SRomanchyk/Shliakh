"""Демо-трекінг: GPS-точки для машин замовлення 1042, що в дорозі, і посилання П-6.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_tracking [--day РРРР-ММ-ДД]
Спершу перезавантажує демо-рейси (дати — відносно дня показу, див. trips/demo_clock.py). Точки йдуть кожні 15 хвилин від виїзду
по плавній дузі між пунктами (справжні точки дасть застосунок водія).
"""

import math
from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from trips.demo_clock import PROGRESS, add_day_argument, clock
from trips.models import Trip
from tracking.models import Position
from tracking.services import record_position, share_link


def curve(a_lat, a_lng, b_lat, b_lng, f):
    """Точка на дузі між A і B (f від 0 до 1): дороги рідко йдуть по прямій."""
    lat = a_lat + (b_lat - a_lat) * f
    lng = a_lng + (b_lng - a_lng) * f
    bend = math.sin(math.pi * f) * 0.35
    return lat + (b_lng - a_lng) * 0.12 * bend, lng - (b_lat - a_lat) * 0.12 * bend


class Command(BaseCommand):
    help = "Завантажує демо GPS-точки для машин у дорозі"

    def add_arguments(self, parser):
        add_day_argument(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        c = clock(options.get("day"))
        call_command("load_demo_trips", day=c.day.isoformat(), stdout=self.stdout)
        trips = Trip.objects.filter(allocation__order__number=1042, status__in=["loading", "in_transit", "unloading"])
        count = 0
        for trip in trips.select_related("tractor", "allocation__order__loading_point", "allocation__order__unloading_point"):
            lp, up = trip.order.loading_point, trip.order.unloading_point
            a = (float(lp.lat), float(lp.lng))
            b = (float(up.lat), float(up.lng))
            if trip.status == Trip.Status.LOADING:
                record_position(trip, Decimal(f"{a[0]:.6f}"), Decimal(f"{a[1]:.6f}"),
                                at=trip.arrived_loading_at, source=Position.Source.DEMO)
                count += 1
            else:
                share = PROGRESS.get(trip.tractor.plate, 0.5)
                start, end = trip.departed_loading_at, trip.eta_unloading_at
                steps = max(int((end - start).total_seconds() / 900 * share), 1)
                for i in range(steps + 1):
                    f = share * i / steps
                    lat, lng = curve(*a, *b, f)
                    at = start + (end - start) * f
                    if trip.status == Trip.Status.UNLOADING:
                        at = min(at, trip.arrived_unloading_at)
                    record_position(trip, Decimal(f"{lat:.6f}"), Decimal(f"{lng:.6f}"), at=at,
                                    speed_kmh=0 if f in (0, 1) else 64, source=Position.Source.DEMO)
                    count += 1
            share_link(trip)
        self.stdout.write(self.style.SUCCESS(f"GPS-точок: {count}, посилань на трекінг: {trips.count()}"))
