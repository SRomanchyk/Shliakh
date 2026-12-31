"""Демо-навантаження: багато рейсів для однієї пари замовник/перевізник — лише для перевірки швидкості.

Запуск із папки server (спершу reset_demo):
    .venv\\Scripts\\python.exe manage.py load_demo_volume --trips 3000

Бере демо-замовлення-зразок (типово №1042: його замовник, відправник, одержувач, точки, вантаж і
перевізник першої частини) і створює копії замовлень по 30 рейсів із підписаним договором.
Рейси — різних статусів (переважно доставлені, частина в роботі й запланованих, кілька скасованих),
з GPS-точками для машин у дорозі й резервами оплати. Записується напряму в базу (bulk_create) —
кроки рейсу не проходять, сповіщення й журнал не пишуться.

Працює лише з DEBUG=True. До reset_demo НЕ підключена; reset_demo видаляє ці дані разом з демо.
"""

import datetime
import math
import random
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from billing.models import TripPayment
from fleet.models import Driver, Tractor, Trailer
from orders.models import Allocation, Order
from tracking.models import Position
from trips.models import Trip, new_platform_code, next_ttn_number

S = Trip.Status
PER_ORDER = 30
NOTE = "Демо-навантаження (load_demo_volume) — для перевірки швидкості списків."
# Частка статусів рейсів (решта — доставлені)
MIX = [(S.PLANNED, 0.12), (S.LOADING, 0.02), (S.IN_TRANSIT, 0.05), (S.UNLOADING, 0.02), (S.CANCELLED, 0.03)]


def pick_status(rnd: random.Random):
    x = rnd.random()
    for status, share in MIX:
        if x < share:
            return status
        x -= share
    return S.DELIVERED


class Command(BaseCommand):
    help = "Створює багато демо-рейсів для перевірки швидкості списків (лише DEBUG)"

    def add_arguments(self, parser):
        parser.add_argument("--trips", type=int, default=3000, help="Скільки рейсів створити (типово 3000)")
        parser.add_argument("--order", type=int, default=1042, help="Номер демо-замовлення-зразка")
        parser.add_argument("--seed", type=int, default=7, help="Зерно випадкових чисел (однаковий результат)")

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("load_demo_volume працює лише в режимі розробки (DEBUG=True).")
        total = options["trips"]
        if total < 1:
            raise CommandError("--trips має бути більше нуля.")
        template = Order.objects.filter(number=options["order"]).first()
        if template is None:
            raise CommandError(f"Немає замовлення №{options['order']}. Спершу: manage.py reset_demo --yes")
        alloc0 = template.allocations.select_related("carrier").first()
        if alloc0 is None:
            raise CommandError(f"У замовленні №{template.number} немає перевізника.")
        carrier = alloc0.carrier
        tractors = list(Tractor.objects.filter(carrier=carrier, is_active=True).order_by("id"))
        trailers = list(Trailer.objects.filter(carrier=carrier, is_active=True, body=template.body).order_by("id"))
        drivers = list(Driver.objects.filter(carrier=carrier, is_active=True).order_by("id"))
        if not (tractors and trailers and drivers):
            raise CommandError(f"У {carrier} немає тягача, причепа «{template.get_body_display()}» чи водія.")

        rnd = random.Random(options["seed"])
        now = timezone.now()
        today = timezone.localdate()
        fee = Decimal(str(settings.PLATFORM_FEE_PER_T))
        skip = {"id", "number", "status", "created_at", "updated_at", "notes", "total_t", "date_from", "date_to"}
        fields = [f.attname for f in Order._meta.concrete_fields if f.attname not in skip]

        orders_n = math.ceil(total / PER_ORDER)
        made = 0
        for k in range(orders_n):
            n = min(PER_ORDER, total - made)
            start = today - datetime.timedelta(days=90 - (k * 90) // orders_n)
            order = Order(**{f: getattr(template, f) for f in fields})
            order.status = Order.Status.IN_PROGRESS
            order.total_t = template.trip_t * PER_ORDER
            order.date_from, order.date_to = start, start + datetime.timedelta(days=40)
            order.notes = NOTE
            order.save()
            allocation = Allocation.objects.create(
                order=order, carrier=carrier, trips=PER_ORDER, rate=alloc0.rate,
                contract_number=f"ДЗ-{order.number}-1", contract_status=Allocation.ContractStatus.SIGNED,
                signed_at=now,
            )
            trips = []
            for i in range(n):
                status = pick_status(rnd)
                day = start + datetime.timedelta(days=i % 40)
                load_at = timezone.make_aware(datetime.datetime.combine(day, datetime.time(7, rnd.randint(0, 59))))
                t = Trip(
                    allocation=allocation, seq=i + 1, date=day,
                    # bulk_create не викликає save(): № ТТН у серії відправника й код платформи — тут (хвиля 5)
                    ttn_number=next_ttn_number(order.shipper, day.year), platform_code=new_platform_code(),
                    status=status, tractor=tractors[(k + i) % len(tractors)],
                    trailer=trailers[(k + i) % len(trailers)], driver=drivers[(k + i) % len(drivers)],
                    planned_t=template.trip_t,
                )
                if status not in (S.PLANNED, S.CANCELLED):
                    t.arrived_loading_at = load_at
                if status in (S.IN_TRANSIT, S.UNLOADING, S.DELIVERED):
                    t.departed_loading_at = load_at + datetime.timedelta(minutes=55)
                    t.loaded_t = template.trip_t - Decimal(rnd.randint(0, 30)) / 100
                    t.loading_ticket = f"Т-{i + 1:04d}"
                    t.eta_unloading_at = t.departed_loading_at + datetime.timedelta(hours=8)
                if status in (S.UNLOADING, S.DELIVERED):
                    t.arrived_unloading_at = t.eta_unloading_at
                if status == S.DELIVERED:
                    t.delivered_at = t.arrived_unloading_at + datetime.timedelta(minutes=50)
                    t.unloaded_t = t.loaded_t - Decimal(rnd.randint(0, 5)) / 100
                    t.unloading_ticket = f"В-{i + 1:04d}"
                    t.signed_shipper_at = t.signed_driver_at = t.departed_loading_at
                    t.signed_consignee_at = t.delivered_at
                trips.append(t)
            Trip.objects.bulk_create(trips)
            payments, positions = [], []
            for t in trips:
                if t.status in (S.DELIVERED, S.IN_TRANSIT, S.UNLOADING) or (t.status == S.LOADING and rnd.random() < .5):
                    freight = (alloc0.rate * t.planned_t).quantize(Decimal("0.01"))
                    payments.append(TripPayment(trip=t, fee_per_t=fee,
                                                reserved_amount=freight + (fee * t.planned_t).quantize(Decimal("0.01"))))
                if t.status == S.IN_TRANSIT:
                    lp, up = template.loading_point, template.unloading_point
                    for step in range(1, 4):
                        f = Decimal(step) / 6
                        positions.append(Position(
                            trip=t, at=now - datetime.timedelta(minutes=30 * (4 - step)), source=Position.Source.DEMO,
                            lat=(lp.lat + (up.lat - lp.lat) * f).quantize(Decimal("0.000001")),
                            lng=(lp.lng + (up.lng - lp.lng) * f).quantize(Decimal("0.000001")),
                        ))
            TripPayment.objects.bulk_create(payments)
            Position.objects.bulk_create(positions)
            made += n
        self.stdout.write(self.style.SUCCESS(
            f"Створено {made} рейсів у {orders_n} замовленнях: {template.customer} — {carrier}."
        ))
