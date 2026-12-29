"""Демо-рейси з прототипу: 12 рейсів замовлення 1042 і 3 рейси замовлення 1036.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_trips [--day РРРР-ММ-ДД]
Спершу перезавантажує демо-замовлення (а з ними компанії, автопарк і точки).
Рейси проходять ті самі кроки, що й справжні. Дати — відносно дня показу (trips/demo_clock.py):
доставлені рейси — у минулі дні, три машини виїхали кілька годин тому й прибудуть за кілька
годин, одна зараз на завантаженні, решта заплановані на наступні дні.
Простої (умови — у load_demo_orders): 1042/02 довго вантажилась (3 год 30 хв), 1042/04 довго
вивантажувалась (4 год 35 хв), 1036/02 стояла в черзі в порту (5 год 40 хв).
"""

import datetime
import math
from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from fleet.models import Tractor
from orders.models import Order
from trips import services
from trips.demo_clock import PROGRESS, add_day_argument, clock
from trips.models import Trip

S = Trip.Status
M = datetime.timedelta(minutes=1)
UNLOADING_MIN = 50  # від прибуття на вивантаження до приймання, хв (без простою)
PLATE = {"t-pt-1": "BH2731EK", "t-pt-2": "BH6604EM", "t-pt-3": "BH1187EP",
         "t-zl-1": "AE7120KT", "t-zl-2": "AE7121KT", "t-dk-1": "AE5561OP"}

# Завершені й заплановані рейси: [тягач, день від дня показу, статус, прибув на завантаження,
#  виїхав, прибув на вивантаження, вага на завантаженні, на вивантаженні]
#  [, хвилин на вивантаженні — за замовчуванням UNLOADING_MIN]
# Рейси «зараз у роботі»: [тягач, "live", статус, хвилин на завантаженні, хвилин у дорозі, вага]
PLAN_1042 = [
    ("t-pt-1", -4, S.DELIVERED, "07:10", "08:05", "16:20", "25.12", "25.08"),
    ("t-pt-2", -4, S.DELIVERED, "07:40", "11:10", "16:55", "24.86", "24.84"),  # простій на завантаженні
    ("t-pt-3", -3, S.DELIVERED, "06:55", "07:50", "15:45", "25.30", "25.02"),  # недостача понад норму — компенсація
    ("t-pt-1", -2, S.DELIVERED, "07:05", "08:00", "16:30", "24.94", "24.91", 275),  # простій на вивантаженні
    ("t-pt-2", -2, S.DELIVERED, "07:35", "08:25", "17:10", "25.08", "25.03"),
    ("t-pt-3", "live", S.UNLOADING, 55, 505, "25.20"),
    ("t-pt-1", "live", S.IN_TRANSIT, 55, 525, "24.78"),
    ("t-pt-2", "live", S.IN_TRANSIT, 50, 545, "25.04"),
    ("t-zl-1", "live", S.LOADING, 70, None, None),
    ("t-zl-2", 1, S.PLANNED, None, None, None, None, None),
    ("t-zl-1", 2, S.PLANNED, None, None, None, None, None),
    ("t-zl-2", 2, S.PLANNED, None, None, None, None, None),
]
PLAN_1036 = [
    ("t-dk-1", -11 + k, S.DELIVERED, "07:20", "08:15", "17:50",
     str(Decimal("25.00") - Decimal("0.07") * k), str(Decimal("24.97") - Decimal("0.07") * k),
     340 if k == 1 else UNLOADING_MIN)  # 1036/02 — черга в порту
    for k in range(3)
]
ORDER_OF_STEPS = [S.PLANNED, S.LOADING, S.IN_TRANSIT, S.UNLOADING, S.DELIVERED]
UNLOADING_SINCE = 25 * M  # машина на вивантаженні вже 25 хвилин


def live_times(c, plate, status, wait_min, road_min):
    """Час рейсу, що йде зараз: прибув, виїхав, прибув на вивантаження/ETA — від «зараз» демо."""
    now = c.now.replace(second=0, microsecond=0)
    if status == S.LOADING:
        return now - wait_min * M, None, None
    road = road_min * M
    if status == S.UNLOADING:
        unl = now - UNLOADING_SINCE
        dep = unl - road
    else:
        # з запасом угору, щоб остання GPS-точка демо не випала на майбутнє
        dep = now - math.ceil(road_min * PROGRESS.get(plate, 0.5)) * M
        unl = dep + road  # очікуване прибуття: попереду, через кілька годин
    return dep - wait_min * M, dep, unl


def schedule(c, row):
    """(дата рейсу, статус, прибув, виїхав, прибуття/ETA, вага завант., вага вивант., хв на вивантаженні)."""
    if row[1] == "live":
        key, _, status, wait_min, road_min, lt = row
        arr, dep, unl = live_times(c, PLATE[key], status, wait_min, road_min)
        return arr.date(), status, arr, dep, unl, lt, None, UNLOADING_MIN
    key, offset, status, arr, dep, unl, lt, ut, *rest = row
    day = c.offset(offset)
    return day, status, c.at(day, arr), c.at(day, dep), c.at(day, unl), lt, ut, (rest[0] if rest else UNLOADING_MIN)


class Command(BaseCommand):
    help = "Завантажує демо-рейси (ТТН) замовлень 1042 і 1036"

    def add_arguments(self, parser):
        add_day_argument(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        c = clock(options.get("day"))
        call_command("load_demo_orders", day=c.day.isoformat(), stdout=self.stdout)
        for number, plan in [(1036, PLAN_1036), (1042, PLAN_1042)]:
            order = Order.objects.get(number=number)
            if number == 1036:  # демо-команда замовлень уже позначила його виконаним; ведемо рейси з нуля
                Order.objects.filter(pk=order.pk).update(status=Order.Status.IN_PROGRESS)
                order.refresh_from_db()
            for row in plan:
                tractor = Tractor.objects.get(plate=PLATE[row[0]], archived_at__isnull=True)
                day, status, arr, dep, unl, lt, ut, unl_min = schedule(c, row)
                allocation = order.allocations.get(carrier=tractor.carrier)
                trip = Trip(allocation=allocation, tractor=tractor, date=day)
                trip.full_clean()
                trip.save()
                step = ORDER_OF_STEPS.index(status)
                if step >= 1:
                    services.arrive_loading(trip, at=arr)
                if step >= 2:
                    services.load(trip, Decimal(lt), ticket=f"Т-{trip.seq:04d}", at=dep, eta=unl)
                if step >= 3:
                    services.arrive_unloading(trip, at=unl)
                if step >= 4:
                    services.deliver(trip, Decimal(ut), ticket=f"В-{trip.seq:04d}", at=unl + unl_min * M,
                                     notify_parties=False)
            order.refresh_from_db()
            count = Trip.objects.filter(allocation__order=order).count()
            self.stdout.write(f"  №{number}: {count} рейсів, {order.get_status_display()}")
        call_command("load_demo_queue", day=c.day.isoformat(), stdout=self.stdout)  # черга (хвиля 2)
        self.stdout.write(self.style.SUCCESS(f"Рейси завантажено (день показу {c})"))
