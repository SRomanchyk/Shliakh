"""Демо-компанії з прототипу: вигадані назви, коди й рахунки.

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_companies
Повторний запуск оновлює ті самі записи (за кодом), дублікатів не буде.
Демо-працівники не можуть увійти: пароль не встановлено.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from companies.models import Company, Membership

C = Company.LegalForm
P = Membership.Position

# (форма, назва, код, адреса, ролі, акредитація, працівник: (прізвище, ім'я, посада, e-mail))
DEMO = [
    (C.TOV, "Агро-Схід", "99000101", "м. Київ, вул. Січових Стрільців, 21", "customer", 2,
     ("Романенко", "Сергій", P.LOGIST, "logist@agro-shid.example")),
    (C.PSP, "Нива Полтавщини", "99000102", "Полтавська обл., с. Мачухи, вул. Шевченка, 2", "shipper", 1,
     ("Ткаченко", "Ігор", P.DIRECTOR, "agronom@nyva.example")),
    (C.TOV, "Ворскла-Елеватор", "99000103", "м. Полтава, вул. Заводська, 12", "shipper,consignee", 2,
     ("Василенко", "Олена", P.DISPATCHER, "dispatch@vorskla-elevator.example")),
    (C.TOV, "Придніпровський КХП", "99000104", "м. Кременчук, вул. Портова, 5", "shipper,consignee", 2,
     ("Лисенко", "Андрій", P.DISPATCHER, "zmina@prydniprovskyi-khp.example")),
    (C.TOV, "Чорноморський зерновий термінал", "99000105",
     "Одеська обл., м. Чорноморськ, вул. Транспортна, 1", "consignee", 2,
     ("Шевчук", "Наталія", P.DISPATCHER, "terminal@chzt.example")),
    # млин приймає зерно й відвантажує борошно (хвиля 4: два потоки черги) — одержувач і відправник
    (C.PRAT, "Столичний млин", "99000106", "м. Київ, вул. Електродна, 4", "shipper,consignee", 1,
     ("Гончар", "Марина", P.LOGIST, "lab@stolychnyi-mlyn.example")),
    (C.TOV, "Дунай-Агротермінал", "99000107", "Одеська обл., м. Ізмаїл, вул. Портова, 7", "consignee", 1,
     ("Мороз", "Тарас", P.DISPATCHER, "port@dunai-agro.example")),
    (C.TOV, "Південьтранс-Агро", "99000108", "м. Одеса, вул. Промислова, 33", "carrier", 3,
     ("Кравець", "Віктор", P.DISPATCHER, "dispatch@pivdentrans.example")),
    (C.TOV, "Зерно-Логістик", "99000109", "м. Дніпро, просп. Слобожанський, 90", "carrier", 2,
     ("Бойко", "Ірина", P.DISPATCHER, "dispatch@zernolog.example")),
    (C.FOP, "Коваленко Олександр Васильович", "9900011012", "м. Миргород, вул. Гоголя, 15", "carrier", 2,
     ("Коваленко", "Олександр", P.DIRECTOR, "kovalenko@fop.example")),
    (C.TOV, "Дніпро-Карго", "99000111", "м. Дніпро, вул. Казакова, 3", "carrier", 2,
     ("Литвиненко", "Максим", P.DISPATCHER, "dispatch@dnipro-cargo.example")),
]


def demo_iban(n: int) -> str:
    """Вигаданий, але формально правильний IBAN (з контрольною сумою)."""
    bban = "305299" + f"{n:019d}"  # 6 цифр коду банку + 19 цифр рахунку
    numeric = int(bban + "301000")  # "UA00" → U=30, A=10, 00
    check = 98 - numeric % 97
    return f"UA{check:02d}{bban}"


class Command(BaseCommand):
    help = "Завантажує демо-компанії й по одному працівнику в кожній"

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        for i, (form, name, code, address, role, level, person) in enumerate(DEMO, start=1):
            roles = role.split(",")
            company, created = Company.objects.update_or_create(
                code=code,
                defaults=dict(
                    legal_form=form, name=name, legal_address=address,
                    is_customer="customer" in roles, is_carrier="carrier" in roles,
                    is_shipper="shipper" in roles, is_consignee="consignee" in roles,
                    accreditation=level, iban=demo_iban(i), bank_name="Демо-банк",
                    phone=f"+38050000{i:04d}",
                    # відправники — платники ПДВ: у ТТН виділяється ПДВ за ставкою вантажу (хвиля 5)
                    is_vat_payer="shipper" in roles, vat_number=f"9900{i:08d}" if "shipper" in roles else "",
                ),
            )
            company.full_clean()

            last, first, position, email = person
            user, user_created = User.objects.get_or_create(
                email=email, defaults=dict(last_name=last, first_name=first)
            )
            if user_created:
                user.set_unusable_password()
                user.save()
            Membership.objects.update_or_create(
                user=user, company=company, defaults=dict(position=position, is_admin=True)
            )
            self.stdout.write(f"{'+' if created else '='} {company}")

        self.stdout.write(self.style.SUCCESS(f"Готово: {len(DEMO)} демо-компаній"))
