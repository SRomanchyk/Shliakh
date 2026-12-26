"""Демо-рейси з прототипу: 12 рейсів замовлення 1042 і 3 рейси замовлення 1036.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_trips
Спершу перезавантажує демо-замовлення (а з ними компанії, автопарк і точки).
Рейси проходять ті самі кроки, що й справжні, з часом із прототипу.
"""

import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from fleet.models import Tractor
from orders.models import Order
from trips import services
from trips.models import Trip

KYIV = ZoneInfo("Europe/Kyiv")
S = Trip.Status
PLATE = {"t-pt-1": "BH2731EK", "t-pt-2": "BH6604EM", "t-pt-3": "BH1187EP",
         "t-zl-1": "AE7120KT", "t-zl-2": "AE7121KT", "t-dk-1": "AE5561OP"}

# [тягач, дата, статус, прибув на завантаження, виїхав, прибуття на вивантаження (факт або ETA),
#  вага на завантаженні, на вивантаженні]
PLAN_1042 = [
    ("t-pt-1", "2026-12-16", S.DELIVERED, "07:10", "08:05", "16:20", "25.12", "25.08"),
    ("t-pt-2", "2026-12-16", S.DELIVERED, "07:40", "08:30", "16:55", "24.86", "24.84"),
    ("t-pt-3", "2026-12-17", S.DELIVERED, "06:55", "07:50", "15:45", "25.30", "25.24"),
    ("t-pt-1", "2026-12-18", S.DELIVERED, "07:05", "08:00", "16:30", "24.94", "24.91"),
    ("t-pt-2", "2026-12-18", S.DELIVERED, "07:35", "08:25", "17:10", "25.08", "25.03"),
    ("t-pt-3", "2026-12-20", S.UNLOADING, "06:20", "07:15", "15:40", "25.20", None),
    ("t-pt-1", "2026-12-20", S.IN_TRANSIT, "07:00", "07:55", "16:40", "24.78", None),
    ("t-pt-2", "2026-12-20", S.IN_TRANSIT, "07:30", "08:20", "17:25", "25.04", None),
    ("t-zl-1", "2026-12-20", S.LOADING, "12:10", None, None, None, None),
    ("t-zl-2", "2026-12-21", S.PLANNED, None, None, None, None, None),
    ("t-zl-1", "2026-12-22", S.PLANNED, None, None, None, None, None),
    ("t-zl-2", "2026-12-22", S.PLANNED, None, None, None, None, None),
]
PLAN_1036 = [
    ("t-dk-1", f"2026-12-{9 + k:02d}", S.DELIVERED, "07:20", "08:15", "17:50",
     str(Decimal("25.00") - Decimal("0.07") * k), str(Decimal("24.97") - Decimal("0.07") * k))
    for k in range(3)
]
ORDER_OF_STEPS = [S.PLANNED, S.LOADING, S.IN_TRANSIT, S.UNLOADING, S.DELIVERED]


def at(day: str, hhmm: str | None):
    if not hhmm:
        return None
    return datetime.datetime.fromisoformat(f"{day}T{hhmm}").replace(tzinfo=KYIV)


class Command(BaseCommand):
    help = "Завантажує демо-рейси (ТТН) замовлень 1042 і 1036"

    @transaction.atomic
    def handle(self, *args, **options):
        call_command("load_demo_orders", stdout=self.stdout)
        for number, plan in [(1036, PLAN_1036), (1042, PLAN_1042)]:
            order = Order.objects.get(number=number)
            if number == 1036:  # демо-команда замовлень уже позначила його виконаним; ведемо рейси з нуля
                Order.objects.filter(pk=order.pk).update(status=Order.Status.IN_PROGRESS)
                order.refresh_from_db()
            for key, day, status, arr, dep, unl, lt, ut in plan:
                tractor = Tractor.objects.get(plate=PLATE[key])
                allocation = order.allocations.get(carrier=tractor.carrier)
                trip = Trip(allocation=allocation, tractor=tractor, date=datetime.date.fromisoformat(day))
                trip.full_clean()
                trip.save()
                step = ORDER_OF_STEPS.index(status)
                if step >= 1:
                    services.arrive_loading(trip, at=at(day, arr))
                if step >= 2:
                    services.load(trip, Decimal(lt), ticket=f"Т-{trip.seq:04d}", at=at(day, dep),
                                  eta=at(day, unl))
                if step >= 3:
                    services.arrive_unloading(trip, at=at(day, unl))
                if step >= 4:
                    services.deliver(trip, Decimal(ut), ticket=f"В-{trip.seq:04d}",
                                     at=at(day, unl) + datetime.timedelta(minutes=50))
            order.refresh_from_db()
            count = Trip.objects.filter(allocation__order=order).count()
            self.stdout.write(f"  №{number}: {count} рейсів, {order.get_status_display()}")
        self.stdout.write(self.style.SUCCESS("Рейси завантажено"))
