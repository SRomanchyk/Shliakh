"""Демо-точки завантаження й вивантаження з прототипу.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_points
Спершу сам завантажує демо-компанії. Повторний запуск оновлює ті самі точки (за назвою).
"""

from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from companies.models import Company
from points.models import Point

K, U = Point.Kind, Point.Use

# (код компанії, назва, тип, призначення, адреса, широта, довгота, години, рампи, черга, контакт)
DEMO = [
    ("99000102", "Тік ПСП «Нива Полтавщини», с. Мачухи", K.THRESHING, U.LOADING,
     "Полтавська обл., с. Мачухи, тік №2", "49.643100", "34.371200",
     "06:00–21:00, у сезон цілодобово", 2, False, "Ткаченко Ігор"),
    ("99000103", "Ворскла-Елеватор, Полтава", K.ELEVATOR, U.BOTH,
     "м. Полтава, вул. Заводська, 12", "49.610100", "34.586200",
     "Цілодобово", 4, False, "Василенко Олена"),
    ("99000104", "Придніпровський КХП, Кременчук", K.ELEVATOR, U.BOTH,
     "м. Кременчук, вул. Портова, 5", "49.058700", "33.431000",
     "07:00–22:00", 3, False, "Лисенко Андрій"),
    ("99000105", "Зерновий термінал, порт Чорноморськ", K.TERMINAL, U.UNLOADING,
     "м. Чорноморськ, вул. Транспортна, 1, в'їзд №3", "46.293600", "30.661400",
     "Цілодобово", 8, True, "Диспетчерська терміналу"),
    ("99000106", "Столичний млин, приймання зерна", K.MILL, U.UNLOADING,
     "м. Київ, вул. Електродна, 4", "50.401200", "30.634500",
     "08:00–20:00", 2, False, "Приймальна лабораторія"),
    ("99000107", "Дунай-Агротермінал, Ізмаїл", K.TERMINAL, U.UNLOADING,
     "м. Ізмаїл, вул. Портова, 7", "45.340200", "28.847100",
     "Цілодобово", 4, True, "Чергова зміна"),
]


class Command(BaseCommand):
    help = "Завантажує демо-точки завантаження й вивантаження"

    @transaction.atomic
    def handle(self, *args, **options):
        call_command("load_demo_companies", stdout=self.stdout)
        for i, (code, name, kind, use, address, lat, lng, hours, ramps, queue, contact) in enumerate(DEMO, 1):
            point = Point.objects.filter(name=name).first() or Point(name=name)
            point.company = Company.objects.get(code=code)
            point.kind, point.use, point.address = kind, use, address
            point.lat, point.lng = Decimal(lat), Decimal(lng)
            point.hours, point.ramps, point.queue_required = hours, ramps, queue
            point.has_scales, point.scales_max_t = True, 60
            point.contact_name, point.contact_phone = contact, f"+38066000{i:04d}"
            point.full_clean()
            point.save()
        self.stdout.write(self.style.SUCCESS(f"Точки: {len(DEMO)}"))
