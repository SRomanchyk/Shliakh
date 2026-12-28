"""Демо-замовлення з прототипу: 1042, 1047, 1036, 1048.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_orders
Спершу сам завантажує демо-компанії, автопарк і точки. Демо-замовлення
перестворюються з нуля (за номерами), інші замовлення не чіпає.
Замовлення проходять ті самі кроки, що й справжні: публікація → пропозиції →
прийняття → підпис договорів.
Дати — відносно дня показу (`--day РРРР-ММ-ДД`, за замовчуванням сьогодні): №1042 у роботі,
№1036 виконано тиждень тому, №1047 і №1048 — попереду. Див. trips/demo_clock.py.
"""

from decimal import Decimal

from django.apps import apps
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from companies.models import Company
from orders import services
from orders.models import CargoType, Offer, Order
from points.models import Point
from trips.demo_clock import add_day_argument, clock
CUSTOMER = "99000101"
CO = {"pt": "99000108", "zl": "99000109", "kv": "9900011012", "dk": "99000111"}
POINT = {
    "nyva": "Тік ПСП «Нива Полтавщини», с. Мачухи",
    "vorskla": "Ворскла-Елеватор, Полтава",
    "khp": "Придніпровський КХП, Кременчук",
    "terminal": "Зерновий термінал, порт Чорноморськ",
    "mlyn": "Столичний млин, приймання зерна",
    "dunai": "Дунай-Агротермінал, Ізмаїл",
}

# номер, вантаж, найменування, ціна/т, т, звідки, куди, з, по (дні від дня показу), км, договори підписано,
# пропозиції: (перевізник, ставка грн/т, рейсів, прийняти)
DEMO = [
    (1036, "Соняшник", "Соняшник", 19800, 75, "khp", "dunai", -11, -8, 560, True,
     [("dk", 2300, 3, True)]),
    (1042, "Кукурудза", "Кукурудза 3 клас, урожай 2026", 8400, 300, "nyva", "terminal",
     -4, 3, 480, True,
     [("pt", 1950, 8, True), ("zl", 1900, 4, True), ("dk", 2050, 6, False)]),
    (1047, "Пшениця", "Пшениця 2 клас", 9100, 125, "vorskla", "mlyn", 2, 6, 345, False,
     [("kv", 1150, 5, True)]),
    (1048, "Пшениця", "Пшениця 3 клас", 8700, 500, "vorskla", "terminal", 7, 21, 470, False,
     [("pt", 1700, 8, False), ("zl", 1680, 6, False), ("kv", 1750, 4, False)]),
]


# Умови простою: (безкоштовний час на завантаженні, год; ставка, грн/год; те саме на вивантаженні).
# Інші замовлення — значення за замовчуванням: 3 год і 0 на кожній точці (простій фіксується, але не
# оплачується). №1048 показує різні норми для завантаження й вивантаження.
IDLE_TERMS = {1036: (3, 300, 3, 300), 1042: (3, 350, 3, 350), 1048: (4, 400, 2, 500)}


class Command(BaseCommand):
    help = "Завантажує демо-замовлення з пропозиціями й розподілом між перевізниками"

    def add_arguments(self, parser):
        add_day_argument(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        c = clock(options.get("day"))
        call_command("load_demo_fleet", stdout=self.stdout)
        call_command("load_demo_points", stdout=self.stdout)
        numbers = [d[0] for d in DEMO]
        if apps.is_installed("trips"):
            # Рейси захищені від видалення разом із замовленням — прибираємо демо-рейси явно
            apps.get_model("trips", "Trip").objects.filter(allocation__order__number__in=numbers).delete()
        Order.objects.filter(number__in=numbers).delete()
        customer = Company.objects.get(code=CUSTOMER)

        for (number, cargo, name, price, total, src, dst, start, end, km, signed, offers) in DEMO:
            lp, up = Point.objects.get(name=POINT[src]), Point.objects.get(name=POINT[dst])
            order = Order(
                number=number, customer=customer, shipper=lp.company, consignee=up.company,
                loading_point=lp, unloading_point=up, cargo_type=CargoType.objects.get(name=cargo),
                cargo_name=name, cargo_price_per_t=Decimal(price),
                accompanying_docs="Посвідчення про якість, фітосанітарний сертифікат",
                total_t=Decimal(total), trip_t=Decimal(25), body="grain",
                date_from=c.offset(start), date_to=c.offset(end), distance_km=km,
            )
            if number in IDLE_TERMS:
                (order.loading_free_hours, order.loading_idle_rate,
                 order.unloading_free_hours, order.unloading_idle_rate) = (Decimal(v) for v in IDLE_TERMS[number])
            order.full_clean()
            order.save()
            services.publish(order)

            accepted = []
            for code, rate, trips, accept in offers:
                offer = Offer(order=order, carrier=Company.objects.get(code=CO[code]), rate=Decimal(rate), trips=trips)
                offer.full_clean()
                offer.save()
                if accept:
                    accepted.append(offer)
            allocations = [services.accept_offer(o) for o in accepted]
            if signed:
                for a in allocations:
                    services.sign_contract(a, "customer")
                    services.sign_contract(a, "carrier")
            elif number == 1047:
                services.sign_contract(allocations[0], "customer")  # чекає підпису перевізника
            if number == 1036:
                Order.objects.filter(pk=order.pk).update(status=Order.Status.COMPLETED)
            order.refresh_from_db()
            self.stdout.write(f"  №{number}: {order.get_status_display()}, рейсів {order.allocated_trips} з {order.planned_trips}")

        self.stdout.write(self.style.SUCCESS(f"Замовлення: {len(DEMO)} (день показу {c})"))
