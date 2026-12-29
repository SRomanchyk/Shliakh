"""Таймери електронної черги без Celery (ті самі сервіси, що у queues/tasks.py).

    python manage.py queue_timers

- нагадування водію й диспетчеру за 2 год до слоту;
- «машина запізнюється»: за ETA не встигає на слот вивантаження;
- «не з'явився»: слот минув + допуск точки (30 хв), а машина не відмітилася — слот звільняється;
- «почався простій»: машина на точці довше за безкоштовний час.
Повторний запуск безпечний.
"""

from django.core.management.base import BaseCommand

from queues import services


class Command(BaseCommand):
    help = "Таймери черги: нагадування, запізнення, «не з'явився», початок простою."

    def handle(self, *args, **options):
        r = services.run_timers()
        self.stdout.write(f"Нагадувань: {r['reminders']}. Запізнень: {r['late']}. "
                          f"Не з'явилися: {r['no_show']}. Почався простій: {r['idle']}.")
