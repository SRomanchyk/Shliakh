"""Перевірка строків спорів без Celery (ті самі сервіси, що у trips/tasks.py).

    python manage.py dispute_deadlines

- спори без відповіді другої сторони понад DISPUTE_RESPONSE_DAYS днів → «Передано оператору»;
- рішення оператора без заперечень понад DISPUTE_ACCEPTANCE_DAYS днів → «Вирішено» / «Вимогу відхилено».
Повторний запуск безпечний.
"""

from django.core.management.base import BaseCommand

from trips import services
from trips.compensation import accept_overdue_settlements


class Command(BaseCommand):
    help = "Строки спорів: передати оператору протерміновані, закрити неоскаржені рішення."

    def handle(self, *args, **options):
        result = services.run_dispute_deadlines()
        settlements = accept_overdue_settlements()  # компенсації (задача 2.7)
        self.stdout.write(
            f"Передано оператору (немає відповіді): {result['escalated']}. "
            f"Рішень прийнято без заперечень: {result['accepted']}. "
            f"Актів врегулювання прийнято мовчанням: {settlements}."
        )
