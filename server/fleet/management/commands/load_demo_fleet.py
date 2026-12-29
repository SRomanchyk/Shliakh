"""Демо-автопарк перевізників з прототипу (вигадані номери, VIN, документи).

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_fleet
Спершу сам завантажує демо-компанії. Повторний запуск нічого не дублює.
"""

import datetime

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from companies.models import Company
from fleet.models import Driver, DriverAssignment, Ownership, Tractor, Trailer, TrailerCoupling

CARRIERS = {"pt": "99000108", "zl": "99000109", "kv": "9900011012", "dk": "99000111"}

# ключ: (перевізник, марка й модель, номер, VIN, рік, свідоцтво, право, договір)
TRACTORS = {
    "t-pt-1": ("pt", "MAN TGX 18.480", "BH 2731 EK", "WMA06XZZ7KM100021", 2021, "САА 512734", "own", ""),
    "t-pt-2": ("pt", "MAN TGX 18.440", "BH 6604 EM", "WMA06XZZ1JM100008", 2019, "САА 498120", "own", ""),
    "t-pt-3": ("pt", "DAF XF 480", "BH 1187 EP", "XLRTEH4300G100055", 2022, "САВ 102388", "leasing",
               "Договір фінансового лізингу № 14/22-Л від 30.09.2022"),
    "t-zl-1": ("zl", "Scania R450", "AE 7120 KT", "YS2R4X20005100047", 2020, "СХЕ 334091", "own", ""),
    "t-zl-2": ("zl", "Scania R450", "AE 7121 KT", "YS2R4X20005100052", 2020, "СХЕ 334092", "rent",
               "Договір оренди ТЗ № 7 від 01.05.2026"),
    "t-kv-1": ("kv", "DAF XF 460", "BI 3318 HA", "XLRTEH4300G100012", 2018, "СХМ 771520", "own", ""),
    "t-dk-1": ("dk", "Renault T 480", "AE 5561 OP", "VF611GVA000100039", 2021, "СХЕ 459903", "own", ""),
}
OWNERSHIP_UNTIL = {"t-pt-3": datetime.date(2027, 9, 30), "t-zl-2": datetime.date(2027, 12, 31)}
# Документи ТЗ: в оренди тягача t-zl-2 строк спливає за 20 днів від дня завантаження демо — автоматична позначка
# «строк права користування спливає» в черзі оператора й у «Автопарку» перевізника, нагадування за 30 днів.
EXPIRING_SOON = {"t-zl-2": 20}

# ключ: (перевізник, марка й модель, номер, кузов, т, свідоцтво)
TRAILERS = {
    "tr-pt-g1": ("pt", "Wielton NW-3", "BH 4417 XO", "grain", 26, "САА 512900"),
    "tr-pt-g2": ("pt", "Schmitz S.KI", "BH 4420 XO", "grain", 25, "САА 498333"),
    "tr-pt-g3": ("pt", "Kögel SKM", "BH 5532 XO", "grain", 25, "САВ 102501"),
    "tr-pt-t1": ("pt", "Krone Profi Liner", "BH 3390 XM", "tent", 22, "САА 440187"),
    "tr-zl-g1": ("zl", "Wielton NW-3", "AE 2201 XT", "grain", 26, "СХЕ 334200"),
    "tr-zl-g2": ("zl", "Wielton NW-3", "AE 2202 XT", "grain", 26, "СХЕ 334201"),
    "tr-kv-g1": ("kv", "Schmitz S.KI", "BI 0712 XB", "grain", 25, "СХМ 771610"),
    "tr-kv-t1": ("kv", "Schmitz S.CS", "BI 0790 XB", "tent", 22, "СХМ 771611"),
    "tr-dk-g1": ("dk", "Wielton NW-3", "AE 9017 XK", "grain", 25, "СХЕ 460010"),
}

# ключ: (перевізник, прізвище, ім'я, посвідчення, категорії, дійсне до)
DRIVERS = {
    "d-pt-1": ("pt", "Мартинюк", "Олег", "ВХК 418230", "B, C, CE", "2031-03-14"),
    "d-pt-2": ("pt", "Гнатюк", "Василь", "ВХК 220917", "B, C, CE", "2028-08-02"),
    "d-pt-3": ("pt", "Ковальчук", "Петро", "ОДА 551204", "C, CE", "2029-11-19"),
    "d-pt-4": ("pt", "Бондар", "Руслан", "ОДА 603318", "B, C, CE", "2030-05-30"),
    "d-zl-1": ("zl", "Савчук", "Дмитро", "ДНА 772015", "C, CE", "2029-01-11"),
    "d-zl-2": ("zl", "Мельник", "Андрій", "ДНА 640981", "B, C, CE", "2030-09-25"),
    "d-kv-1": ("kv", "Коваленко", "Олександр", "ПТА 318842", "B, C, CE", "2032-06-07"),
    "d-dk-1": ("dk", "Литвин", "Сергій", "ДНА 509337", "C, CE", "2028-12-16"),
}

# (тягач, водій, з, по) — у хронологічному порядку
ASSIGNMENTS = [
    ("t-pt-1", "d-pt-2", "2026-09-01", "2026-11-30"),
    ("t-pt-1", "d-pt-1", "2026-12-01", None),
    ("t-pt-2", "d-pt-3", "2026-07-15", None),
    ("t-pt-3", "d-pt-4", "2026-10-01", "2026-12-10"),
    ("t-pt-3", "d-pt-2", "2026-12-11", None),
    ("t-zl-1", "d-zl-1", "2026-05-01", None),
    ("t-zl-2", "d-zl-2", "2026-05-01", None),
    ("t-kv-1", "d-kv-1", "2026-07-01", None),
    ("t-dk-1", "d-dk-1", "2026-08-01", None),
]

# (тягач, причіп, з, по): BH 2731 EK у листопаді з тентом, з грудня — із зерновозом
COUPLINGS = [
    ("t-pt-1", "tr-pt-t1", "2026-11-01", "2026-11-30"),
    ("t-pt-1", "tr-pt-g1", "2026-12-01", None),
    ("t-pt-2", "tr-pt-g2", "2026-07-15", None),
    ("t-pt-3", "tr-pt-g3", "2026-10-01", None),
    ("t-zl-1", "tr-zl-g1", "2026-05-01", None),
    ("t-zl-2", "tr-zl-g2", "2026-05-01", None),
    ("t-kv-1", "tr-kv-g1", "2026-08-01", None),
    ("t-dk-1", "tr-dk-g1", "2026-08-01", None),
]


# Документи ТЗ (рішення 29.12.2026, хвиля 2): перевірені оператором лише записи, що показують перевірку, —
# машина й водій головного демо-рейсу (BH 2731 EK + BH 4417 XO, Мартинюк): у картці рейсу «документи перевірено».
VERIFIED = {"t-pt-1", "tr-pt-g1", "d-pt-1"}
# Зі сканами-заглушками (reset_demo / --scans): перевірені й кілька неперевірених — черга оператора
# «документи на перевірці» не порожня. Решта — без сканів (перевізник ще не завантажив).
WITH_SCANS = VERIFIED | {"t-pt-2", "tr-pt-g2", "d-pt-3", "t-zl-1", "t-zl-2", "d-zl-1"}


def d(value):
    return datetime.date.fromisoformat(value) if value else None


def save_clean(obj):
    obj.full_clean()
    obj.save()
    return obj


def attach_demo_scans(tractors, trailers, drivers) -> int:
    """Скани-заглушки (PDF з написом DEMO) — щоб оператору було що звіряти. Лише де скану ще немає."""
    from companies.management.commands.load_demo_documents import demo_pdf

    count = 0
    plan = [(tractors, ("reg_cert_scan",)), (trailers, ("reg_cert_scan",)), (drivers, ("license_scan",))]
    for items, fields in plan:
        for key, obj in items.items():
            if key not in WITH_SCANS:
                continue
            for field in fields:
                if getattr(obj, field):
                    continue
                getattr(obj, field).save(f"demo-{key}-{field}.pdf", ContentFile(demo_pdf(f"{field} {obj}")),
                                         save=False)
                count += 1
            if isinstance(obj, (Tractor, Trailer)) and obj.ownership != Ownership.OWN and not obj.ownership_scan:
                obj.ownership_scan.save(f"demo-{key}-ownership.pdf", ContentFile(demo_pdf(f"ownership {obj}")),
                                        save=False)
                count += 1
            obj.save()
    return count


def demo_records():
    """Уже завантажені демо-записи за ключами: (тягачі, причепи, водії)."""
    live = {"archived_at__isnull": True}
    tractors = {k: Tractor.objects.filter(vin=row[3], **live).first() for k, row in TRACTORS.items()}
    trailers = {k: Trailer.objects.filter(reg_cert_number=row[5], **live).first() for k, row in TRAILERS.items()}
    drivers = {k: Driver.objects.filter(license_number=row[3]).first() for k, row in DRIVERS.items()}
    return tuple({k: v for k, v in items.items() if v is not None} for items in (tractors, trailers, drivers))


def load_demo_scans() -> int:
    """Для reset_demo: скани-заглушки до вже завантаженого демо-автопарку; показові записи лишаються перевіреними."""
    tractors, trailers, drivers = demo_records()
    count = attach_demo_scans(tractors, trailers, drivers)
    now = timezone.now()
    for model, items in ((Tractor, tractors), (Trailer, trailers), (Driver, drivers)):
        model.objects.filter(pk__in=[x.pk for k, x in items.items() if k in VERIFIED], docs_verified_at__isnull=True) \
            .update(docs_verified_at=now)
    return count


class Command(BaseCommand):
    help = "Завантажує демо-автопарк: тягачі, причепи, водії й прив'язки з періодами"

    def add_arguments(self, parser):
        parser.add_argument("--scans", action="store_true",
                            help="Додати скани-заглушки документів (для черги оператора; reset_demo робить це сам)")

    @transaction.atomic
    def handle(self, *args, **options):
        call_command("load_demo_companies", stdout=self.stdout)
        carriers = {k: Company.objects.get(code=code) for k, code in CARRIERS.items()}

        tractors = {}
        for key, (c, model, plate, vin, year, cert, own, doc) in TRACTORS.items():
            t = Tractor.objects.filter(vin=vin, archived_at__isnull=True).first() or Tractor(vin=vin)
            t.carrier, t.make_model, t.plate, t.year = carriers[c], model, plate, year
            t.reg_cert_number, t.ownership, t.ownership_doc = cert, own, doc
            t.ownership_valid_to = OWNERSHIP_UNTIL.get(key)
            if key in EXPIRING_SOON:
                t.ownership_valid_to = timezone.localdate() + datetime.timedelta(days=EXPIRING_SOON[key])
            tractors[key] = save_clean(t)

        trailers = {}
        for key, (c, model, plate, body, cap, cert) in TRAILERS.items():
            t = Trailer.objects.filter(reg_cert_number=cert, archived_at__isnull=True).first() or Trailer(reg_cert_number=cert)
            t.carrier, t.make_model, t.plate, t.body, t.capacity_t = carriers[c], model, plate, body, cap
            t.ownership = Ownership.OWN
            trailers[key] = save_clean(t)

        drivers = {}
        for i, (key, (c, last, first, lic, cats, valid)) in enumerate(DRIVERS.items(), start=1):
            dr = Driver.objects.filter(license_number=lic).first() or Driver(license_number=lic)
            dr.carrier, dr.last_name, dr.first_name = carriers[c], last, first
            dr.phone, dr.license_categories, dr.license_valid_to = f"+38067000{i:04d}", cats, d(valid)
            drivers[key] = save_clean(dr)

        DriverAssignment.objects.filter(tractor__in=tractors.values()).delete()
        for t, dr, start, end in ASSIGNMENTS:
            save_clean(DriverAssignment(tractor=tractors[t], driver=drivers[dr], date_from=d(start), date_to=d(end)))

        TrailerCoupling.objects.filter(tractor__in=tractors.values()).delete()
        for t, tr, start, end in COUPLINGS:
            save_clean(TrailerCoupling(tractor=tractors[t], trailer=trailers[tr], date_from=d(start), date_to=d(end)))

        if options.get("scans"):
            attach_demo_scans(tractors, trailers, drivers)

        # Документи ТЗ (рішення 29.12.2026, хвиля 2): демо-машини й водії — «не перевірено», як у житті; перевіреними
        # лишаються лише ті, що показують перевірку (VERIFIED). Решту оператор перевіряє в адмінці сам.
        now = timezone.now()
        for model, items in ((Tractor, tractors), (Trailer, trailers), (Driver, drivers)):
            ok = [x.pk for k, x in items.items() if k in VERIFIED]
            model.objects.filter(pk__in=ok, docs_verified_at__isnull=True).update(docs_verified_at=now)
            model.objects.filter(pk__in=[x.pk for x in items.values()]).exclude(pk__in=ok) \
                .update(docs_verified_at=None, docs_verified_by=None)

        self.stdout.write(self.style.SUCCESS(
            f"Автопарк: {len(tractors)} тягачів, {len(trailers)} причепів, {len(drivers)} водіїв, "
            f"{len(ASSIGNMENTS)} прив'язок водіїв, {len(COUPLINGS)} зчіпок"
        ))
