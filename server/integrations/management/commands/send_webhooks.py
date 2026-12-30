"""Відправити події для зовнішніх систем з черги (integrations/webhooks.py).

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py send_webhooks
Поки на платформі INTEGRATION_WEBHOOKS_ENABLED=False, команда лише показує, скільки подій чекає.
"""

from django.core.management.base import BaseCommand

from integrations.webhooks import send_due


class Command(BaseCommand):
    help = "Відправляє події з черги вебхуків (якщо відправку ввімкнено на платформі)"

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100, help="Скільки відправлень за один запуск")

    def handle(self, *args, **options):
        result = send_due(limit=options["limit"])
        if not result["enabled"]:
            self.stdout.write(f"Відправку вимкнено (INTEGRATION_WEBHOOKS_ENABLED=False). "
                              f"Чекають відправки: {result['pending']}.")
            return
        self.stdout.write(self.style.SUCCESS(
            f"Доставлено: {result['sent']}, не вдалося (буде повтор): {result['failed']}."))
