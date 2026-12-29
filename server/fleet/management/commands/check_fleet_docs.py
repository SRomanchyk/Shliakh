"""Перевірка документів ТЗ і водіїв (те саме, що щоденна задача fleet.tasks.daily_doc_checks).

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py check_fleet_docs
Без Redis розклад Celery не працює — цю команду можна поставити в Планувальник Windows раз на день.
"""

import datetime

from django.core.management.base import BaseCommand

from fleet.doc_checks import run_all


class Command(BaseCommand):
    help = "Перевіряє документи ТЗ і водіїв: дублі номерів, формат VIN, строки; надсилає нагадування про строки"

    def add_arguments(self, parser):
        parser.add_argument("--day", help="Перевірити станом на дату РРРР-ММ-ДД (для перевірки й демо)")

    def handle(self, *args, **options):
        day = datetime.date.fromisoformat(options["day"]) if options.get("day") else None
        r = run_all(day)
        self.stdout.write(self.style.SUCCESS(
            f"Документи ТЗ: перевірено записів {r['checked']}, нових позначок {r['new_flags']} "
            f"(потребують уваги {r['attention']}), нагадувань перевізникам {r['reminders']}."
        ))
