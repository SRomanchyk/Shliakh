"""Демо-точки завантаження й вивантаження з прототипу.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_points
Спершу сам завантажує демо-компанії й демо-набір КАТОТТГ. Повторний запуск оновлює ті самі точки
(за назвою). Компанія з першого стовпця — власник складу; вона ж «додала» точку.
"""

from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from companies.models import Company
from points.katottg import settlement_for_demo
from points.models import Point, PointLink, Territory
from queues import services as queue_services  # два потоки черги

K, U = Point.Kind, Point.Use

# (код компанії, назва, тип, призначення, код КАТОТТГ (демо), вулиця, номер, широта, довгота, графік,
#  рампи, черга, машин/год, контакт, примітки)
H24 = {d: [["00:00", "24:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
WORKDAYS = {**{d: [["08:00", "20:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}, "sat": [["08:00", "14:00"]]}
DAY_7_22 = {d: [["07:00", "22:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
DEMO = [
    ("99000102", "Тік ПСП «Нива Полтавщини», с. Мачухи", K.THRESHING, U.LOADING,
     "DEMO53010201", "вул. Польова", "2", "49.643100", "34.371200",
     {d: [["06:00", "21:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}, 2, False, 4,
     "Ткаченко Ігор", "Тік №2. В'їзд з боку траси Полтава — Мачухи, за АЗС праворуч."),
    ("99000103", "Ворскла-Елеватор, Полтава", K.ELEVATOR, U.BOTH,
     "DEMO53010101", "вул. Заводська", "12", "49.610100", "34.586200", H24, 4, False, 8,
     "Василенко Олена", "Ворота №1 — приймання, ворота №2 — відвантаження."),
    ("99000104", "Придніпровський КХП, Кременчук", K.ELEVATOR, U.BOTH,
     "DEMO53020101", "вул. Портова", "5", "49.058700", "33.431000", DAY_7_22, 3, False, 6,
     "Лисенко Андрій", ""),
    ("99000105", "Зерновий термінал, порт Чорноморськ", K.TERMINAL, U.UNLOADING,
     "DEMO51010201", "вул. Транспортна", "1", "46.293600", "30.661400", H24, 8, True, 12,
     "Диспетчерська терміналу", "В'їзд №3. Без запису в чергу на територію не пускають."),
    ("99000106", "Столичний млин, Київ", K.MILL, U.BOTH,
     "DEMO80", "вул. Електродна", "4", "50.401200", "30.634500", WORKDAYS, 2, False, 4,
     "Приймальна лабораторія", "Ворота №1 — приймання зерна (лабораторія), ворота №2 — склад борошна."),
    ("99000107", "Дунай-Агротермінал, Ізмаїл", K.TERMINAL, U.UNLOADING,
     "DEMO51020101", "вул. Портова", "7", "45.340200", "28.847100", H24, 4, True, 6,
     "Чергова зміна", ""),
]

# Перейменовані демо-точки: повторний запуск на старій базі оновлює ту саму точку, а не створює дубль
OLD_NAMES = {"Столичний млин, Київ": ["Столичний млин, приймання зерна"]}

# черга (хвиля 2): точки із записом на час, але без обов'язкового запису — тік показує чергу на завантаженні
SLOTS_OPTIONAL = {"Тік ПСП «Нива Полтавщини», с. Мачухи"}

# Два потоки черги: КХП приймає зерно за записом (слоти, обов'язково) цілодобово-вечірнім графіком точки,
# а відвантажує борошно й зерно живою чергою вдень по буднях — свій графік і пропускна здатність.
# Решта точок — однакові налаштування в обох потоках (як було до поділу).
TWO_FLOWS = {
    "Придніпровський КХП, Кременчук": {
        "unloading": {"queue_mode": "slots", "queue_required": True, "throughput_per_hour": 6,
                      "late_tolerance_min": 45, "schedule": {}},
        "loading": {"queue_mode": "live", "queue_required": False, "throughput_per_hour": 3,
                    "late_tolerance_min": 30,
                    "schedule": {**{d: [["08:00", "18:00"]] for d in ("mon", "tue", "wed", "thu", "fri")},
                                 "sat": [["08:00", "13:00"]], "sun": []}},
    },
    # Млин (хвиля 4): приймає зерно за записом (слоти, без обов'язкового запису) у години роботи точки,
    # а борошно відвантажує живою чергою по буднях 09:00–17:00 — 2 машини на годину (палети, навантажувач).
    "Столичний млин, Київ": {
        "unloading": {"queue_mode": "slots", "queue_required": False, "throughput_per_hour": 4,
                      "late_tolerance_min": 30, "schedule": {}},
        "loading": {"queue_mode": "live", "queue_required": False, "throughput_per_hour": 2,
                    "late_tolerance_min": 30,
                    "schedule": {**{d: [["09:00", "17:00"]] for d in ("mon", "tue", "wed", "thu", "fri")},
                                 "sat": [], "sun": []}},
    },
}


class Command(BaseCommand):
    help = "Завантажує демо-точки завантаження й вивантаження"

    @transaction.atomic
    def handle(self, *args, **options):
        call_command("load_demo_companies", stdout=self.stdout)

        for i, row in enumerate(DEMO, 1):
            (code, name, kind, use, settlement, street, building, lat, lng, schedule, ramps, queue,
             throughput, contact, note) = row
            point = Point.objects.filter(name__in=[name, *OLD_NAMES.get(name, [])]).first() or Point(name=name)
            point.name = name
            owner = Company.objects.get(code=code)
            point.company, point.added_by = owner, owner
            point.kind, point.use = kind, use
            point.settlement = settlement_for_demo(Territory, settlement)
            point.street, point.building = street, building
            point.lat, point.lng = Decimal(lat), Decimal(lng)
            point.schedule, point.ramps = schedule, ramps
            point.has_scales, point.scales_max_t = True, 60
            point.contact_name, point.contact_phone = contact, f"+38066000{i:04d}"
            point.entrance_note = note
            # демо: половина точок перевірена оператором, половина — ні (видно обидві позначки)
            point.verification = Point.Verification.VERIFIED if i % 2 else Point.Verification.UNVERIFIED
            point.full_clean()
            point.save()
            mode = Point.QueueMode.SLOTS if queue or name in SLOTS_OPTIONAL else Point.QueueMode.NONE
            same = {"queue_mode": mode, "queue_required": queue, "throughput_per_hour": throughput,
                    "late_tolerance_min": 30, "schedule": {}}
            queue_services.save_flows(point, TWO_FLOWS.get(name) or {"loading": same, "unloading": same})
            PointLink.ensure(point, owner, PointLink.Source.OWNER)
        self.stdout.write(self.style.SUCCESS(f"Точки: {len(DEMO)}"))
