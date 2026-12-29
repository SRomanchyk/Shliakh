"""Імпорт офіційного Кодифікатора адміністративно-територіальних одиниць (КАТОТТГ) Мінрозвитку.

Запуск із папки server:
    .venv\\Scripts\\python.exe manage.py import_katottg шлях\\до\\kodyfikator.xlsx

Приймає XLSX або CSV у форматі офіційного файлу (стовпці «Перший рівень» … «Додатковий рівень»,
«Категорія об'єкта», «Назва об'єкта»). Повторний запуск оновлює наявні записи за кодом.
Після імпорту точки з демо-населених пунктів переводяться на справжні, а демо-записи,
якими ніхто не користується, видаляються (`--keep-demo` — лишити).
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from points.katottg import import_official, read_official, relink_demo
from points.models import Point, Territory


class Command(BaseCommand):
    help = "Імпортує КАТОТТГ з офіційного файлу (XLSX або CSV)"

    def add_arguments(self, parser):
        parser.add_argument("path", help="Файл КАТОТТГ (.xlsx або .csv)")
        parser.add_argument("--keep-demo", action="store_true", help="Не чіпати демо-набір")

    def handle(self, *args, path, keep_demo=False, **options):
        try:
            rows = list(read_official(path))
        except FileNotFoundError as e:
            raise CommandError(f"Файл не знайдено: {path}") from e
        except ValueError as e:
            raise CommandError(str(e)) from e
        if not rows:
            raise CommandError("У файлі не знайдено жодного запису КАТОТТГ.")
        with transaction.atomic():
            created, updated = import_official(Territory, rows)
            self.stdout.write(self.style.SUCCESS(f"КАТОТТГ: нових {created}, оновлено {updated}."))
            if not keep_demo:
                moved, removed = relink_demo(Territory, Point)
                left = Point.objects.filter(settlement__is_demo=True).count()
                self.stdout.write(f"Точок переведено з демо-набору: {moved}; демо-записів видалено: {removed}.")
                if left:
                    self.stdout.write(self.style.WARNING(
                        f"Точок лишилося на демо-населених пунктах: {left} — оберіть пункт вручну в адмінці."
                    ))
