"""Демо-колеги для перевірки прав за посадами (docs/roles-draft.md).

Демо-компанії мають по одному працівнику, а компанії з однієї людини можна все — обмежень не видно.
Ця команда додає колег у дві компанії, щоб побачити різницю в кабінеті:

- «Зерно-Логістик» (перевізник): керівник, логіст без права підпису, бухгалтер. Диспетчер Ірина Бойко
  (адміністратор) тепер не бачить сум і не підписує договір; підписує керівник.
- «Агро-Схід» (замовник): керівник, бухгалтер, диспетчер. Логіст Сергій Романенко (адміністратор) отримує
  право підпису, але резервує оплату тепер бухгалтер або керівник.

Окрема команда, не частина reset_demo: без неї демо працює як раніше. Запуск: manage.py load_demo_colleagues
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from companies.models import Company, Membership

P = Membership.Position

COLLEAGUES = {
    "99000109": [  # Зерно-Логістик
        ("Савчук", "Петро", P.DIRECTOR, "director@zernolog.example"),
        ("Олійник", "Дарина", P.LOGIST, "logist@zernolog.example"),
        ("Мельник", "Ганна", P.ACCOUNTANT, "buh@zernolog.example"),
    ],
    "99000101": [  # Агро-Схід
        ("Захарченко", "Ольга", P.DIRECTOR, "director@agro-shid.example"),
        ("Кузьменко", "Людмила", P.ACCOUNTANT, "buh@agro-shid.example"),
        ("Павленко", "Олег", P.DISPATCHER, "dispatch@agro-shid.example"),
    ],
}


class Command(BaseCommand):
    help = "Додає демо-колег із різними посадами в «Зерно-Логістик» і «Агро-Схід» (права за посадами)"

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        for code, people in COLLEAGUES.items():
            company = Company.objects.filter(code=code).first()
            if company is None:
                self.stdout.write(self.style.WARNING(f"Немає компанії {code}: спершу load_demo_companies"))
                continue
            for last, first, position, email in people:
                user, created = User.objects.get_or_create(email=email, defaults=dict(last_name=last, first_name=first))
                if created:
                    user.set_unusable_password()
                    user.save()
                Membership.objects.update_or_create(user=user, defaults=dict(company=company, position=position))
                self.stdout.write(f"{'+' if created else '='} {company}: {first} {last} ({position})")
        Membership.objects.filter(user__email="logist@agro-shid.example").update(can_sign=True)
        self.stdout.write(self.style.SUCCESS("Готово: демо-колеги додані (вхід — кнопками демо-входу)"))
