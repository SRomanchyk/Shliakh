"""Демо власного транспорту замовника (рішення 30.12.2026).

Запуск із папки server (його викликає й reset_demo):
    .venv\\Scripts\\python.exe manage.py load_demo_own_fleet [--day РРРР-ММ-ДД]

Додає компанію «Полтава-Агроінвест» — замовника, що водночас перевізник, із власним автопарком (2 тягачі,
2 зерновози, 2 водії) і замовлення 200 т пшениці (8 рейсів) з Ворскла-Елеватора в порт Чорноморськ: 3 рейси
компанія везе своїм транспортом (один уже доставлено вчора, один заплановано на завтра), решта 5 — на ринку
для перевізників. Для власних рейсів немає договору-заявки, рахунків, резерву й плати платформи.
Вхід: logist@poltava-agro.example (компанія з однієї людини — може все). Повторний запуск перестворює
саме це замовлення (за позначкою в примітках), автопарк і компанію оновлює без дублікатів.
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from companies.management.commands.load_demo_companies import demo_iban
from companies.models import Company, Membership
from fleet.models import Driver, DriverAssignment, Ownership, Tractor, Trailer, TrailerCoupling
from orders import services as order_services
from orders.models import CargoType, Order
from points.models import Point
from trips import services
from trips.demo_clock import add_day_argument, clock
from trips.models import Trip

MARK = "[демо: свій транспорт]"
CODE = "99000112"
EMAIL = "logist@poltava-agro.example"
SHIPPER, CONSIGNEE = "99000103", "99000105"
LOADING, UNLOADING = "Ворскла-Елеватор, Полтава", "Зерновий термінал, порт Чорноморськ"

# (марка й модель, номер, VIN, рік, свідоцтво)
TRACTORS = [
    ("Volvo FH 460", "BI 4410 KA", "YV2RT40A5LB100071", 2021, "СХМ 880101"),
    ("MAN TGX 18.470", "BI 4412 KA", "WMA06XZZ3LM100093", 2020, "СХМ 880102"),
]
# (марка й модель, номер, т, свідоцтво)
TRAILERS = [
    ("Wielton NW-3", "BI 7021 XA", 26, "СХМ 880201"),
    ("Kögel SKM", "BI 7022 XA", 25, "СХМ 880202"),
]
# (прізвище, ім'я, посвідчення, телефон)
DRIVERS = [
    ("Олійник", "Богдан", "ПТА 770134", "+380670009901"),
    ("Кравчук", "Микола", "ПТА 770188", "+380670009902"),
]


def save_clean(obj):
    obj.full_clean()
    obj.save()
    return obj


class Command(BaseCommand):
    help = "Демо: замовник із власним автопарком везе частину рейсів свого замовлення"

    def add_arguments(self, parser):
        add_day_argument(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        c = clock(options.get("day"))
        call_command("load_demo_points", stdout=self.stdout)  # з ними й демо-компанії

        company, _ = Company.objects.update_or_create(code=CODE, defaults=dict(
            legal_form=Company.LegalForm.TOV, name="Полтава-Агроінвест",
            legal_address="м. Полтава, вул. Половки, 64", is_customer=True, is_carrier=True,
            is_shipper=False, is_consignee=False, accreditation=2, iban=demo_iban(12), bank_name="Демо-банк",
            phone="+380500000012",
        ))
        company.full_clean()
        User = get_user_model()
        user, created = User.objects.get_or_create(email=EMAIL, defaults=dict(last_name="Мирошниченко",
                                                                             first_name="Андрій"))
        if created:
            user.set_unusable_password()
            user.save()
        Membership.objects.update_or_create(user=user, company=company, defaults=dict(
            position=Membership.Position.DIRECTOR, is_admin=True))

        # Старе демо-замовлення — разом із рейсами (рейси захищають частину розподілу від видалення)
        old = Order.objects.filter(notes__startswith=MARK, customer=company)
        Trip.objects.filter(allocation__order__in=old).delete()
        old.delete()

        since = c.offset(-60)
        tractors = []
        for model, plate, vin, year, cert in TRACTORS:
            t = Tractor.objects.filter(vin=vin, archived_at__isnull=True).first() or Tractor(vin=vin)
            t.carrier, t.make_model, t.plate, t.year = company, model, plate, year
            t.reg_cert_number, t.ownership = cert, Ownership.OWN
            tractors.append(save_clean(t))
        trailers = []
        for model, plate, cap, cert in TRAILERS:
            t = Trailer.objects.filter(reg_cert_number=cert, archived_at__isnull=True).first() \
                or Trailer(reg_cert_number=cert)
            t.carrier, t.make_model, t.plate, t.body, t.capacity_t = company, model, plate, Trailer.Body.GRAIN, cap
            t.ownership = Ownership.OWN
            trailers.append(save_clean(t))
        drivers = []
        for last, first, lic, phone in DRIVERS:
            dr = Driver.objects.filter(license_number=lic).first() or Driver(license_number=lic)
            dr.carrier, dr.last_name, dr.first_name, dr.phone = company, last, first, phone
            dr.license_categories, dr.license_valid_to = "B, C, CE", c.offset(365 * 4)
            drivers.append(save_clean(dr))
        DriverAssignment.objects.filter(tractor__in=tractors).delete()
        TrailerCoupling.objects.filter(tractor__in=tractors).delete()
        for tractor, trailer, driver in zip(tractors, trailers, drivers):
            save_clean(DriverAssignment(tractor=tractor, driver=driver, date_from=since))
            save_clean(TrailerCoupling(tractor=tractor, trailer=trailer, date_from=since))

        order = Order(
            customer=company, shipper=Company.objects.get(code=SHIPPER),
            consignee=Company.objects.get(code=CONSIGNEE), loading_point=Point.objects.get(name=LOADING),
            unloading_point=Point.objects.get(name=UNLOADING), cargo_type=CargoType.objects.get(name="Пшениця"),
            cargo_name="Пшениця 2 клас, урожай 2026", cargo_price_per_t=Decimal("9000"), packaging="Навалом",
            total_t=Decimal("200"), trip_t=Decimal("25"), body=Trailer.Body.GRAIN,
            date_from=c.offset(-2), date_to=c.offset(12), rate_unit=Order.RateUnit.PER_T,
            budget_rate=Decimal("1650"), distance_km=520,
            notes=f"{MARK} Частину рейсів везе власний автопарк замовника, решта — на ринку.",
        )
        order.full_clean()
        order.save()
        order_services.publish(order)
        allocation, _ = order_services.take_own_trips(order, 3)

        # Рейс 1 — доставлено вчора; рейс 2 — заплановано на завтра; третій власний рейс ще не призначено
        day = c.offset(-1)
        trip = save_clean(Trip(allocation=allocation, tractor=tractors[0], date=day))
        services.arrive_loading(trip, at=c.at(day, "07:30"))
        services.load(trip, Decimal("24.92"), ticket="Т-0001", at=c.at(day, "08:20"), eta=c.at(day, "17:10"))
        services.arrive_unloading(trip, at=c.at(day, "17:05"))
        services.deliver(trip, Decimal("24.88"), ticket="В-0001", at=c.at(day, "17:05") + datetime.timedelta(minutes=50),
                         notify_parties=False)
        save_clean(Trip(allocation=allocation, tractor=tractors[1], date=c.offset(1)))

        order.refresh_from_db()
        self.stdout.write(self.style.SUCCESS(
            f"Свій транспорт: замовлення №{order.number} — {allocation.trips} з {order.planned_trips} рейсів везе "
            f"{company}, вільних на ринку {order.free_trips}"
        ))
