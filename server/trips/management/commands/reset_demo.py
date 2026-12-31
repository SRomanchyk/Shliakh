"""Скинути демо повністю й завантажити наново — одна команда перед показом.

Запуск із папки server:
    .venv\\Scripts\\python.exe manage.py reset_demo --day 2027-01-15 --yes

Що видаляє: усі демо-компанії та все, що з ними пов'язано, включно з доданим на репетиції —
користувачі й компанії з поштою на «.example» (і зареєстровані через сайт тестові компанії,
якщо пошта на «.example»), їхні тягачі, причепи, водії, точки, замовлення, рейси, резерви,
спори, рахунки, відгуки, документи, запрошення і записи журналу дій про них.

Що НІКОЛИ не чіпає:
- операторів платформи (is_staff / is_superuser), навіть з поштою на «.example»;
- компанії, де є хоч один працівник не з «.example» або оператор;
- замовлення, у яких є така «справжня» компанія: тоді команда нічого не видаляє й пояснює чому.

Далі завантажує демо наново: load_demo_tracking → load_demo_payments (з рахунками) →
load_demo_documents → load_demo_reviews,
усі з тим самим днем показу (--day, за замовчуванням сьогодні). Працює лише з DEBUG=True.
"""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from audit.models import AuditEntry
from companies.management.commands.load_demo_companies import DEMO as DEMO_COMPANIES
from companies.models import Company, CompanyDocument, Invitation, Membership
from fleet.models import Driver, Tractor, Trailer
from orders.models import Order
from points.models import Point
from trips.demo_clock import add_day_argument, clock
from trips.models import Dispute, Trip

DEMO_DOMAIN = ".example"
DEMO_CODES = {row[2] for row in DEMO_COMPANIES}


def is_demo_email(email: str) -> bool:
    return (email or "").strip().lower().endswith(DEMO_DOMAIN)


def demo_scope():
    """Що саме видалити. Повертає словник наборів записів (QuerySet) і список перешкод."""
    User = get_user_model()
    operator = Q(is_staff=True) | Q(is_superuser=True)

    # Компанія «справжня», якщо в ній є хоч один працівник не з .example або оператор
    real_company_ids = set(
        Membership.objects.filter(~Q(user__email__iendswith=DEMO_DOMAIN) | Q(user__is_staff=True)
                                  | Q(user__is_superuser=True)).values_list("company_id", flat=True)
    )
    demo_company_ids = set(
        Membership.objects.filter(user__email__iendswith=DEMO_DOMAIN).values_list("company_id", flat=True)
    ) | set(Company.objects.filter(code__in=DEMO_CODES, memberships__isnull=True).values_list("id", flat=True))
    demo_company_ids -= real_company_ids
    companies = Company.objects.filter(id__in=demo_company_ids)

    users = User.objects.filter(email__iendswith=DEMO_DOMAIN).exclude(operator).exclude(
        memberships__company_id__in=real_company_ids
    )

    # Замовлення, у яких бере участь демо-компанія, і чи всі учасники в них — демо
    touches = (Q(customer__in=companies) | Q(shipper__in=companies) | Q(consignee__in=companies)
               | Q(loading_point__company__in=companies) | Q(unloading_point__company__in=companies)
               | Q(offers__carrier__in=companies) | Q(allocations__carrier__in=companies))
    involved = Order.objects.filter(touches).distinct()
    not_demo = ~Q(id__in=demo_company_ids)
    mixed = involved.filter(
        Q(customer__in=Company.objects.filter(not_demo)) | Q(shipper__in=Company.objects.filter(not_demo))
        | Q(consignee__in=Company.objects.filter(not_demo))
        | Q(loading_point__company__in=Company.objects.filter(not_demo))
        | Q(unloading_point__company__in=Company.objects.filter(not_demo))
        | Q(offers__carrier__in=Company.objects.filter(not_demo))
        | Q(allocations__carrier__in=Company.objects.filter(not_demo))
    ).distinct()
    orders = involved.exclude(id__in=mixed.values("id"))
    trips = Trip.objects.filter(Q(allocation__order__in=orders) | Q(tractor__carrier__in=companies)).distinct()

    obstacles = [f"замовлення №{o.number} (є і демо-, і справжні учасники)" for o in mixed.order_by("number")]
    foreign_disputes = Dispute.objects.filter(opened_company__in=companies).exclude(trip__in=trips)
    obstacles += [f"спір за рейсом {d.trip} відкрила демо-компанія у справжньому рейсі" for d in foreign_disputes]
    foreign_trips = trips.exclude(allocation__order__in=orders)
    obstacles += [f"рейс {t} демо-тягача у справжньому замовленні" for t in foreign_trips]

    return {
        "companies": companies,
        "users": users,
        "orders": orders,
        "trips": trips,
        "tractors": Tractor.objects.filter(carrier__in=companies),
        "trailers": Trailer.objects.filter(carrier__in=companies),
        "drivers": Driver.objects.filter(carrier__in=companies),
        # Спільний довідник (Д-1): точки, якими володіє демо-компанія або які вона додала без власника,
        # крім тих, що потрібні справжнім замовленням (у них демо-компанія просто зникне з «хто додав»)
        "points": Point.objects.filter(Q(company__in=companies) | Q(company__isnull=True, added_by__in=companies))
        .exclude(id__in=Order.objects.exclude(id__in=orders.values("id")).values("loading_point_id"))
        .exclude(id__in=Order.objects.exclude(id__in=orders.values("id")).values("unloading_point_id")),
        "documents": CompanyDocument.objects.filter(company__in=companies),
        "invitations": Invitation.objects.filter(company__in=companies),
        "disputes": Dispute.objects.filter(trip__in=trips),
        "audit": AuditEntry.objects.filter(Q(company__in=companies) | Q(user__in=users)),
    }, obstacles


LABELS = [
    ("companies", "компаній"), ("users", "користувачів (.example)"), ("orders", "замовлень"),
    ("trips", "рейсів (з резервами, GPS-точками, подіями)"), ("disputes", "спорів"),
    ("tractors", "тягачів"), ("trailers", "причепів"), ("drivers", "водіїв"), ("points", "точок"),
    ("documents", "документів компаній"), ("invitations", "запрошень колег"), ("audit", "записів журналу дій"),
]


def stored_files(scope) -> list:
    """Скан-копії, які треба прибрати з диска після видалення записів."""
    files = [d.file for d in scope["documents"] if d.file]
    for v in list(scope["tractors"]) + list(scope["trailers"]):
        files += [f for f in (v.reg_cert_scan, v.ownership_scan) if f]
    files += [dr.license_scan for dr in scope["drivers"] if dr.license_scan]
    return files


class Command(BaseCommand):
    help = "Видаляє всі демо-дані (включно з доданими на репетиції) і завантажує демо наново"

    def add_arguments(self, parser):
        add_day_argument(parser)
        parser.add_argument("--yes", action="store_true", help="Не питати підтвердження")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("reset_demo працює лише в режимі розробки (DEBUG=True): на робочому сервері "
                               "демо-дані не скидаємо.")
        c = clock(options.get("day"))
        scope, obstacles = demo_scope()

        self.stdout.write(f"Буде видалено (день показу після скидання — {c}):")
        for key, label in LABELS:
            self.stdout.write(f"  {label}: {scope[key].count()}")
        names = ", ".join(sorted(str(x) for x in scope["companies"]))
        if names:
            self.stdout.write(f"  Компанії: {names}")
        numbers = ", ".join(f"№{n}" for n in scope["orders"].order_by("number").values_list("number", flat=True))
        if numbers:
            self.stdout.write(f"  Замовлення: {numbers}")
        self.stdout.write("Оператори платформи й компанії без працівників на «.example» лишаються.")

        if obstacles:
            raise CommandError("Нічого не видалено: демо-дані переплетені зі справжніми — "
                               + "; ".join(obstacles) + ". Розберіться з цим в адмінці.")

        if not options["yes"]:
            try:
                answer = input("Видалити це й завантажити демо наново? Введіть «так»: ").strip().lower()
            except EOFError:  # запуск без клавіатури — вважаємо, що відповіді «так» не було
                answer = ""
            if answer not in ("так", "y", "yes", "т"):
                self.stdout.write("Скасовано, нічого не змінено.")
                return

        with transaction.atomic():
            files = stored_files(scope)
            counts = self.wipe(scope)
            day = c.day.isoformat()
            call_command("load_demo_tracking", day=day, stdout=self.stdout)
            call_command("load_demo_payments", stdout=self.stdout)
            call_command("load_demo_compensations", stdout=self.stdout)  # недовіз 1042/03 (задача 2.7)
            call_command("load_demo_documents", day=day, stdout=self.stdout)
            call_command("load_demo_reviews", stdout=self.stdout)
            # Колеги на посадах — щоб у демо було видно права (рішення 28.12.2026, хвиля Г-1)
            call_command("load_demo_colleagues", stdout=self.stdout)
            # Карта замовлень: відкриті замовлення з різних областей (market/management/commands)
            call_command("load_demo_market", day=day, stdout=self.stdout)
            # власний транспорт замовника: частина рейсів замовлення — своїм автопарком (рішення 30.12.2026)
            call_command("load_demo_own_fleet", day=day, stdout=self.stdout)
            # автопарк і водій: скани-заглушки документів ТЗ — черга оператора «документи на перевірці» не порожня
            from fleet.management.commands.load_demo_fleet import load_demo_scans
            self.stdout.write(f"Скани документів ТЗ (заглушки): {load_demo_scans()}")
            transaction.on_commit(lambda: [f.storage.delete(f.name) for f in files])

        self.stdout.write(self.style.SUCCESS(
            f"Демо скинуто й завантажено наново на {c}. Видалено: компаній {counts['companies']}, "
            f"замовлень {counts['orders']}, рейсів {counts['trips']}."
        ))

    @staticmethod
    def wipe(scope) -> dict:
        """Видаляємо в порядку, якого вимагають захищені зв'язки (PROTECT)."""
        counts = {k: scope[k].count() for k, _ in LABELS}
        user_ids = list(scope["users"].values_list("id", flat=True))
        company_ids = list(scope["companies"].values_list("id", flat=True))
        # журнал — першим: після видалення компаній і користувачів посилання на них обнуляться
        AuditEntry.objects.filter(Q(company_id__in=company_ids) | Q(user_id__in=user_ids)).delete()
        # рахунки й акти на фрахт захищають рейси й компанії (PROTECT): спершу коригування до них, потім документи
        from billing.models import FreightBill, InvoiceCorrection

        bills = FreightBill.objects.filter(Q(carrier_id__in=company_ids) | Q(customer_id__in=company_ids))
        InvoiceCorrection.objects.filter(freight_bill__in=bills).delete()
        bills.delete()
        Trip.objects.filter(id__in=list(scope["trips"].values_list("id", flat=True))).delete()
        Order.objects.filter(id__in=list(scope["orders"].values_list("id", flat=True))).delete()
        for key in ("tractors", "trailers", "drivers", "points"):
            scope[key].model.objects.filter(id__in=list(scope[key].values_list("id", flat=True))).delete()
        Company.objects.filter(id__in=company_ids).delete()  # з працівниками, документами, запрошеннями
        get_user_model().objects.filter(id__in=user_ids).delete()
        return counts
