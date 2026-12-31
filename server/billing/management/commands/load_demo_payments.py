"""Демо-розрахунки для наявних демо-рейсів: резерви, підписи приймання, виплати, рахунки.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_payments
Рейси не перезавантажує; повторний запуск нічого не дублює.
Замовник резервує оплату за добу до завантаження. Доставлені рейси підписано
сторонами (крім 1042/05 — показує «у резерві, чекає підпису одержувача»).
Рейси перевізника «Зерно-Логістик» лишаються без резерву — щоб було що натиснути.
Рахунок на послуги платформи виставляється на кожен доставлений рейс (зазвичай уже при доставці).
Рахунки й акти на фрахт з вибраних ТТН (billing/freight_bills.py): замовлення 1036 — один документ на всі
три ТТН, акт підписано замовником; замовлення 1042 — документ на 1042/01 і 1042/02, чекає підпису.
1042/03 і 1042/04 лишаються доставленими без рахунку — щоб сформувати самому; 1042/05 — без підпису
одержувача, його вибрати не можна.
"""

import datetime

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from billing import freight_bills, invoices, services
from billing.models import FreightBill, TripPayment
from trips.models import Trip

S = Trip.Status
UNSIGNED = {"1042/05"}  # № замовлення / № рейсу (Trip.order_ref)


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
            if trip.status == S.DELIVERED and trip.order_ref not in UNSIGNED and not trip.signed_consignee_at:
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
        issued = 0
        for trip in Trip.objects.filter(status=S.DELIVERED, allocation__order__number__in=[1036, 1042]):
            before = trip.invoices.count()
            issued += len(invoices.issue_invoices(trip)) - before
        bills = self.freight_bills()
        self.stdout.write(self.style.SUCCESS(
            f"Резервів: {reserved}, підписано приймань: {signed}, нових рахунків: {issued}, "
            f"рахунків і актів на фрахт: {bills}"))

    @staticmethod
    def freight_bills() -> int:
        """Демо-документи на фрахт (див. опис модуля). Повторний запуск нічого не дублює: ТТН, що вже в чинному
        документі, не вибираються."""
        made = 0
        for refs, sign in ((["1036/01", "1036/02", "1036/03"], True), (["1042/01", "1042/02"], False)):
            trips = [t for t in Trip.objects.filter(status=S.DELIVERED).select_related("allocation__carrier")
                     if t.order_ref in refs]
            trips = [t for t in trips if not freight_bills.blocked_reason(t)]
            if len(trips) != len(refs):
                continue
            last = max(t.delivered_at for t in trips)
            bill = freight_bills.create(trips[0].allocation.carrier, [t.pk for t in trips],
                                        on=timezone.localdate(last) + datetime.timedelta(days=1))
            if sign:
                freight_bills.sign(bill, None)
                FreightBill.objects.filter(pk=bill.pk).update(signed_at=last + datetime.timedelta(days=2))
            made += 1
        return made
