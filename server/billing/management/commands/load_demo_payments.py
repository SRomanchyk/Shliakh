"""Демо-розрахунки для наявних демо-рейсів: резерви, підписи приймання, виплати.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_payments
Рейси не перезавантажує; повторний запуск нічого не дублює.
Замовник резервує оплату за добу до завантаження. Доставлені рейси підписано
сторонами (крім 1042/05 — показує «у резерві, чекає підпису одержувача»).
Рейси перевізника «Зерно-Логістик» лишаються без резерву — щоб було що натиснути.
"""

import datetime

from django.core.management.base import BaseCommand
from django.db import transaction

from billing import services
from billing.models import TripPayment
from trips.models import Trip

S = Trip.Status
UNSIGNED = {"1042/05"}


class Command(BaseCommand):
    help = "Демо-резерви й виплати для демо-рейсів"

    @transaction.atomic
    def handle(self, *args, **options):
        trips = Trip.objects.filter(
            allocation__order__number__in=[1036, 1042],
            status__in=[S.IN_TRANSIT, S.UNLOADING, S.DELIVERED],
        ).select_related("allocation__order")
        reserved = signed = 0
        for trip in trips:
            if trip.status == S.DELIVERED and trip.ttn_number not in UNSIGNED and not trip.signed_consignee_at:
                Trip.objects.filter(pk=trip.pk).update(
                    signed_shipper_at=trip.departed_loading_at,
                    signed_driver_at=trip.departed_loading_at,
                    signed_consignee_at=trip.delivered_at + datetime.timedelta(minutes=15),
                )
                signed += 1
            if services.payment_of(trip) is None:
                p = services.reserve(trip)
                TripPayment.objects.filter(pk=p.pk).update(
                    reserved_at=trip.arrived_loading_at - datetime.timedelta(days=1),
                )
                reserved += 1
        self.stdout.write(self.style.SUCCESS(f"Резервів: {reserved}, підписано приймань: {signed}"))
