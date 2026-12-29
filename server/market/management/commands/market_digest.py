"""Зведення за збереженими пошуками: нові замовлення, про які ще не сповіщали (не частіше ніж раз на годину).

Запуск із папки server (раз на годину планувальником Windows або cron):
    .venv\\Scripts\\python.exe manage.py market_digest
"""

from django.core.management.base import BaseCommand

from market.services import send_digest


class Command(BaseCommand):
    help = "Надсилає зведення про нові замовлення за збереженими пошуками перевізників"

    def handle(self, *args, **options):
        n = send_digest()
        self.stdout.write(self.style.SUCCESS(f"Зведень надіслано: {n}"))
