"""Координати населених пунктів, громад, районів і областей з OpenStreetMap (одноразово).

Запуск із папки server (файл — вивантаження Overpass API, див. docs/osm-coordinates.md):
    .venv\\Scripts\\python.exe manage.py import_osm_coords шлях\\до\\ua_places.json
    ... --dry-run   — лише звіт, без запису в базу

Спершу має бути імпортовано КАТОТТГ (`import_katottg`). Повторний запуск оновлює координати;
внесені вручну (джерело «Вручну») не чіпає. Дані © учасники OpenStreetMap, ліцензія ODbL.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from points import osm_coords
from points.models import Territory


class Command(BaseCommand):
    help = "Імпортує координати одиниць КАТОТТГ з вивантаження OpenStreetMap (Overpass JSON)"

    def add_arguments(self, parser):
        parser.add_argument("path", help="JSON з Overpass API")
        parser.add_argument("--dry-run", action="store_true", help="Лише звіт, без запису")

    def handle(self, *args, path, dry_run=False, **options):
        try:
            elements = osm_coords.read_elements(path)
        except FileNotFoundError as e:
            raise CommandError(f"Файл не знайдено: {path}") from e
        except ValueError as e:
            raise CommandError(f"Не вдалося прочитати JSON: {e}") from e
        if not Territory.objects.filter(is_demo=False).exists():
            self.stdout.write(self.style.WARNING(
                "Офіційний КАТОТТГ ще не імпортовано (лише демо-набір) — зіставлення за кодом не спрацює."))
        plan, report = osm_coords.match(Territory, elements)
        for line in report.lines():
            self.stdout.write(line)
        if report.ambiguous_examples:
            self.stdout.write("Приклади неоднозначних: " + "; ".join(report.ambiguous_examples[:5]))
        if report.missing_examples:
            self.stdout.write("Приклади не знайдених: " + "; ".join(report.missing_examples[:5]))
        if dry_run:
            self.stdout.write(self.style.WARNING("Пробний запуск: у базу нічого не записано."))
            return
        with transaction.atomic():
            saved = osm_coords.apply(Territory, plan)
        self.stdout.write(self.style.SUCCESS(f"Записано координати: {saved}. Джерело: © учасники OpenStreetMap (ODbL)."))
