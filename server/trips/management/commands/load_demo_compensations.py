"""Демо-компенсація недовозу (задача 2.7): рейс 1042/03 приїхав з недостачею понад норму.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_compensations
Викликається з reset_demo після демо-резервів (load_demo_payments). Повторний запуск нічого не дублює.

Сценарій іде тими самими кроками, що й справжній: замовник «Агро-Схід» відкриває спір про недостачу
(сума рахується системою за формулою 4.2 — претензія формується одразу), перевізник погоджується,
формується акт врегулювання; замовник підписав, черга перевізника — щоб у демо було що натиснути.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from trips import compensation, services
from trips.models import Dispute, Trip

TTN = "1042/03"  # № замовлення / № рейсу в ньому (№ ТТН тепер у серії відправника, хвиля 5)


class Command(BaseCommand):
    help = "Демо-компенсація недовозу за рейсом 1042/03"

    @transaction.atomic
    def handle(self, *args, **options):
        trip = Trip.objects.filter(
            allocation__order__number=1042, seq=3, status=Trip.Status.DELIVERED,
        ).select_related(
            "allocation__order__customer", "allocation__carrier").first()
        if trip is None:
            self.stdout.write(f"Рейсу {TTN} немає — спершу load_demo_trips.")
            return
        if trip.disputes.filter(reason=Dispute.Reason.SHORTAGE).exists():
            self.stdout.write(f"Компенсація за {TTN} уже є.")
            return
        order = trip.order
        dispute = services.open_dispute(
            trip, order.customer, Dispute.Role.CUSTOMER, Dispute.Reason.SHORTAGE,
            f"Недостача {trip.shortage_t} т за талонами {trip.loading_ticket} і {trip.unloading_ticket}: "
            "понад норму природного убутку. Пломби на місці, у дорозі машина зупинялася на 40 хв поза маршрутом.",
            late_ok=True,  # демо-рейс доставлено «в минулому» відносно дня показу — строк 24 год не перевіряємо
        )
        services.respond_dispute(dispute, trip.carrier, agree=True,
                                 text="Погоджуємося: недостача понад норму, компенсуємо утриманням з фрахту.")
        comp = dispute.compensation
        compensation.sign_settlement(comp, "customer")
        comp.refresh_from_db()
        self.stdout.write(self.style.SUCCESS(
            f"Компенсація {comp.number}: {comp.amount} грн, утримується з фрахту {comp.withheld_amount} грн "
            "(акт підписав замовник, черга перевізника)"))
