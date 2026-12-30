"""Демо для карти замовлень: ще кілька опублікованих замовлень з різних областей.

Запуск із папки server (його викликає й reset_demo):
    .venv\\Scripts\\python.exe manage.py load_demo_market [--day РРРР-ММ-ДД]

Додає демо-точки завантаження (Миргород, Дніпро, Павлоград, Кам'янське, Біла Церква, Фастів,
Білгород-Дністровський; «хто додав» — демо-замовник, власника немає) і 9 відкритих замовлень
демо-замовника «Агро-Схід» без пропозицій: зерно (зерновоз) і борошно чи цукор (тент), ставки за т
і за рейс, одне — «запит цін». Повторний запуск перестворює саме ці замовлення (за позначкою в
примітках), інших не чіпає. Замовлення проходять ту саму публікацію, що й справжні.

Ще одне замовлення (хвиля 4) — борошно зі «Столичного млина» (точка з двома потоками черги: зерно приймає,
борошно відвантажує) до Дунай-Агротерміналу, тент; його вже розподілено перевізнику «Південьтранс-Агро» з
підписаним договором — на карті його немає, зате видно у відправника (млин), перевізника й у потоці
«Відвантаження» черги млина, щойно перевізник призначить машини.
"""

from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from companies.models import Company
from orders import services
from orders.models import CargoType, Offer, Order
from points.katottg import settlement_for_demo
from points.models import Point, Territory, distance_m
from trips.demo_clock import add_day_argument, clock

MARK = "[демо: карта замовлень]"
CUSTOMER = "99000101"
K, U = Point.Kind, Point.Use
H_DAY = {d: [["07:00", "20:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat")}

# (ключ, назва, тип, код КАТОТТГ (демо), вулиця, номер, широта, довгота, примітка для водіїв)
POINTS = [
    ("myrhorod", "Миргородський елеватор", K.ELEVATOR, "DEMO53030101", "вул. Залізнична", "3",
     "49.968200", "33.609100", "Ваги на в'їзді, черга вздовж вулиці праворуч."),
    ("suprunivka", "Тік ФГ «Супрунівське», с. Супрунівка", K.THRESHING, "DEMO53010202", "вул. Степова", "1",
     "49.552600", "34.513800", "Ґрунтова дорога 300 м від траси, у дощ — лише повнопривідні."),
    ("dnipro", "Дніпровський елеватор", K.ELEVATOR, "DEMO12010101", "вул. Берегова", "40",
     "48.433800", "35.006100", "Відвантаження — ворота №4."),
    ("pavlohrad", "Склад «Павлоград-Агро»", K.WAREHOUSE, "DEMO12020101", "вул. Промислова", "8",
     "48.520900", "35.866600", ""),
    ("kamianske", "Кам'янський КХП", K.ELEVATOR, "DEMO12030101", "просп. Аношкіна", "101",
     "48.509400", "34.613200", "Пропуск оформлюють на КПП за ТТН."),
    ("bila", "Білоцерківський млин, склад готової продукції", K.MILL, "DEMO32020101", "вул. Сквирське шосе", "12",
     "49.796900", "30.098600", "Рампа №2, завантаження палет боковим навантажувачем."),
    ("fastiv", "Фастівський елеватор", K.ELEVATOR, "DEMO32030101", "вул. Елеваторна", "2",
     "50.081300", "29.913700", ""),
    ("bilhorod", "Склад «Аккерман-Зерно», Білгород-Дністровський", K.WAREHOUSE, "DEMO51030101",
     "вул. Шабська", "55", "46.188400", "30.338300", "Під'їзд з боку траси М-15."),
]
EXISTING = {
    "vorskla": "Ворскла-Елеватор, Полтава",
    "khp": "Придніпровський КХП, Кременчук",
    "terminal": "Зерновий термінал, порт Чорноморськ",
    "mlyn": "Столичний млин, Київ",
    "dunai": "Дунай-Агротермінал, Ізмаїл",
}

# (вантаж, найменування, т, звідки, куди, відправник, одержувач, кузов, ставка, бюджет, з, по (дні від показу))
ORDERS = [
    ("Кукурудза", "Кукурудза 3 клас", 250, "myrhorod", "terminal", "99000103", "99000105", "grain",
     "per_t", 1750, 3, 12),
    ("Пшениця", "Пшениця 2 клас", 150, "suprunivka", "mlyn", "99000102", "99000106", "grain",
     "per_t", 1300, 1, 5),
    ("Соняшник", "Соняшник, вологість до 8 %", 200, "dnipro", "dunai", "99000104", "99000107", "grain",
     "per_t", 2100, 4, 14),
    ("Ячмінь", "Ячмінь фуражний", 125, "pavlohrad", "terminal", "99000104", "99000105", "grain",
     "per_trip", 48000, 2, 9),
    ("Кукурудза", "Кукурудза 3 клас", 300, "kamianske", "terminal", "99000104", "99000105", "grain",
     "per_t", None, 5, 20),
    ("Борошно", "Борошно пшеничне в/г, мішки 50 кг", 66, "bila", "khp", "99000104", "99000104", "tent",
     "per_trip", 21000, 2, 6),
    ("Пшениця", "Пшениця 3 клас", 175, "fastiv", "terminal", "99000103", "99000105", "grain",
     "per_t", 1850, 6, 16),
    ("Ріпак", "Ріпак", 100, "bilhorod", "dunai", "99000103", "99000107", "grain",
     "per_t", 950, 1, 7),
    ("Ячмінь", "Ячмінь пивоварний", 100, "vorskla", "dunai", "99000103", "99000107", "grain",
     "per_t", 2050, 8, 18),
]


# Ціна вантажу, грн/т (для компенсації недостачі; для зерна й олійних обов'язкова — ПС-13)
CARGO_PRICE = {"Кукурудза": 8400, "Пшениця": 9000, "Соняшник": 20000, "Ячмінь": 7800, "Ріпак": 21000, "Борошно": 14000}


class Command(BaseCommand):
    help = "Демо для карти замовлень: відкриті замовлення з різних областей"

    def add_arguments(self, parser):
        add_day_argument(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        c = clock(options.get("day"))
        call_command("load_demo_points", stdout=self.stdout)
        customer = Company.objects.get(code=CUSTOMER)
        Order.objects.filter(notes__startswith=MARK, customer=customer).delete()

        points = {k: Point.objects.get(name=name) for k, name in EXISTING.items()}
        for i, (key, name, kind, code, street, building, lat, lng, note) in enumerate(POINTS, 1):
            p = Point.objects.filter(name=name).first() or Point(name=name)
            p.company, p.added_by = None, customer
            p.kind, p.use = kind, U.LOADING
            p.settlement = settlement_for_demo(Territory, code)
            p.street, p.building = street, building
            p.lat, p.lng = Decimal(lat), Decimal(lng)
            p.schedule = H_DAY
            p.entrance_note = note
            p.contact_name, p.contact_phone = "Черговий диспетчер", f"+38067100{i:04d}"
            p.verification = Point.Verification.VERIFIED if i % 2 else Point.Verification.UNVERIFIED
            p.full_clean()
            p.save()
            points[key] = p

        for (cargo, name, total, src, dst, shipper, consignee, body, unit, budget, start, end) in ORDERS:
            lp, up = points[src], points[dst]
            km = distance_m(lp.lat, lp.lng, up.lat, up.lng) / 1000
            order = Order(
                customer=customer, shipper=Company.objects.get(code=shipper),
                consignee=Company.objects.get(code=consignee), loading_point=lp, unloading_point=up,
                cargo_type=CargoType.objects.get(name=cargo), cargo_name=name, cargo_price_per_t=Decimal(CARGO_PRICE[cargo]),
                packaging="Мішки" if body == "tent" else "Навалом",
                total_t=Decimal(total), trip_t=Decimal(22 if body == "tent" else 25), body=body,
                date_from=c.offset(start), date_to=c.offset(end), rate_unit=unit,
                budget_rate=Decimal(budget) if budget else None,
                distance_km=round(km * 1.25),  # дорогою приблизно на чверть довше, ніж по прямій
                notes=f"{MARK} Оплата — після підпису акта одержувачем.",
            )
            order.full_clean()
            order.save()
            services.publish(order)
        self.stdout.write(self.style.SUCCESS(f"Карта замовлень: відкритих демо-замовлень {len(ORDERS)}"))
        flour = mill_flour_order(c, customer, points)
        self.stdout.write(f"  Борошно з млина: №{flour.number}, {flour.get_status_display().lower()}")


FLOUR_MARK = "[демо: борошно з млина]"
PT = "99000108"  # Південьтранс-Агро — має тентовий причіп


def mill_flour_order(c, customer, points) -> Order:
    """Борошно зі «Столичного млина» (потік «Відвантаження») на експорт через Ізмаїл: розподілено й підписано."""
    from django.apps import apps

    old = Order.objects.filter(notes__startswith=FLOUR_MARK, customer=customer)
    if apps.is_installed("trips"):  # рейси захищені від видалення разом із замовленням
        apps.get_model("trips", "Trip").objects.filter(allocation__order__in=old).delete()
    old.delete()
    lp, up = points["mlyn"], points["dunai"]
    km = distance_m(lp.lat, lp.lng, up.lat, up.lng) / 1000
    order = Order(
        customer=customer, shipper=lp.company, consignee=up.company, loading_point=lp, unloading_point=up,
        cargo_type=CargoType.objects.get(name="Борошно"), cargo_name="Борошно пшеничне 1 ґатунок, мішки 50 кг",
        cargo_price_per_t=Decimal(CARGO_PRICE["Борошно"]), packaging="Мішки по 50 кг на палетах",
        accompanying_docs="Посвідчення про якість, декларація виробника",
        total_t=Decimal(88), trip_t=Decimal(22), body="tent", date_from=c.offset(3), date_to=c.offset(10),
        rate_unit=Order.RateUnit.PER_TRIP, budget_rate=Decimal(26000), distance_km=round(km * 1.25),
        loading_point_note="Склад борошна, ворота №2; завантаження палет навантажувачем",
        notes=f"{FLOUR_MARK} Відвантаження — жива черга складу борошна по буднях 09:00–17:00.",
    )
    order.full_clean()
    order.save()
    services.publish(order)
    offer = Offer(order=order, carrier=Company.objects.get(code=PT), rate=Decimal(25500), trips=order.planned_trips)
    offer.full_clean()
    offer.save()
    allocation = services.accept_offer(offer)
    services.sign_contract(allocation, "customer")
    services.sign_contract(allocation, "carrier")
    order.refresh_from_db()
    return order
