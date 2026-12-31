"""Закриття місяця: акти наданих послуг платформи замовникам (billing/statements.py).

    manage.py close_platform_month                    # попередній місяць
    manage.py close_platform_month --month 2027-03    # конкретний місяць
    manage.py close_platform_month --month 2027-03 --company 12

Повторний запуск нічого не дублює. Заодно акти без підпису й зауважень, старші за
PLATFORM_ACT_ACCEPT_DAYS днів, позначаються прийнятими мовчанням. Для Планувальника Windows —
щодня або 1-го числа кожного місяця.
"""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from billing import statements


class Command(BaseCommand):
    help = "Акти наданих послуг платформи за місяць (ідемпотентно)"

    def add_arguments(self, parser):
        parser.add_argument("--month", help="Місяць РРРР-ММ; без нього — попередній")
        parser.add_argument("--company", type=int, help="Лише для цього замовника (id компанії)")

    def handle(self, *args, **options):
        try:
            period = statements.parse_month(options["month"]) if options.get("month") else statements.previous_month()
            acts = statements.close_month(period, customer_id=options.get("company"))
        except ValidationError as e:
            raise CommandError(e.messages[0]) from e
        accepted = statements.accept_overdue()
        title = statements.period_title(period)
        if acts:
            for act in acts:
                self.stdout.write(f"Акт № {act.number} — {act.customer}: {act.total} грн "
                                  f"({'до сплати ' + str(act.due_total) + ' грн' if act.due_total else 'сплачено резервами'})")
            self.stdout.write(self.style.SUCCESS(f"За {title} сформовано актів: {len(acts)}."))
        else:
            self.stdout.write(f"За {title} нових актів немає (усе вже закрито або рейсів не було).")
        if accepted:
            self.stdout.write(f"Прийнято мовчанням актів: {accepted}.")
