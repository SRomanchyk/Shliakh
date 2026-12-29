"""Демо-черга на демо-точках (хвиля 2). Викликається в кінці load_demo_trips (а отже й reset_demo).

Запуск окремо (після демо-рейсів):  .venv\\Scripts\\python.exe manage.py load_demo_queue [--day РРРР-ММ-ДД]

Більшість записів черги з'являється сама — з кроків демо-рейсів (прибуття, завантаження). Ця команда
додає те, чого кроки не дають:
- заплановані рейси №1042 на тік «Нива Полтавщини» отримують слоти завантаження (тік — режим «Слоти»);
- машина, що зараз на тіку, викликана на заїзд «ваги 1»;
- у порту Чорноморськ: машина на вивантаженні — у черзі; слот однієї з машин у дорозі підтверджено,
  друга чекає підтвердження запропонованого слоту.
Повторний запуск безпечний.
"""

import datetime

from django.core.management.base import BaseCommand
from django.db import transaction

from orders.models import Order
from queues import services as q
from queues.models import Visit
from trips.demo_clock import add_day_argument, clock
from trips.models import Trip

S, V = Trip.Status, Visit.State


class Command(BaseCommand):
    help = "Демо-черга: слоти, виклик на заїзд, черга в порту"

    def add_arguments(self, parser):
        add_day_argument(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        c = clock(options.get("day"))
        now = c.now
        order = Order.objects.filter(number=1042).first()
        if order is None:
            self.stdout.write("Демо-черга: немає замовлення №1042 — спершу load_demo_trips.")
            return
        trips = Trip.objects.filter(allocation__order=order).select_related("allocation__order").order_by("seq")
        booked = 0
        for i, t in enumerate(trips.filter(status=S.PLANNED)):
            if q.visit_of(t, Visit.Side.LOADING) is not None \
                    or not q.is_slots(order.loading_point, Visit.Side.LOADING):
                continue
            wins = [w for w in q.free_slots(order.loading_point, Visit.Side.LOADING, t.date, now=now) if w["free"] > 0]
            if wins:
                pick = wins[min(2 + i, len(wins) - 1)]  # 08:00, 09:00 … — не всі на відкриття
                q.book(t, Visit.Side.LOADING, pick["start"], now=now)
                booked += 1
        # Машина на тіку: викликано на заїзд
        for t in trips.filter(status=S.LOADING):
            v = q.visit_of(t, Visit.Side.LOADING)
            if v is not None and v.state == V.WAITING:
                q.call(v, "ваги 1, далі до складу №2", now=now - datetime.timedelta(minutes=10))
        # Порт: перша машина в дорозі — слот підтверджено
        first = True
        for t in trips.filter(status=S.IN_TRANSIT):
            v = q.visit_of(t, Visit.Side.UNLOADING)
            if v is not None and v.state == V.BOOKED and not v.slot_confirmed and first:
                v.slot_confirmed = True
                v.save(update_fields=["slot_confirmed"])
                first = False
        in_queue = Visit.objects.filter(trip__allocation__order=order, state__in=Visit.IN_QUEUE).count()
        self.stdout.write(f"  Черга: заброньовано слотів {booked}, машин у черзі {in_queue}")
