from django.apps import AppConfig


class BillingConfig(AppConfig):
    name = 'billing'
    verbose_name = 'Розрахунки'

    def ready(self):
        from . import signals  # noqa: F401 — рахунки при доставці рейсу
