from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    name = 'notifications'
    verbose_name = 'Сповіщення (С-4)'

    def ready(self):
        from . import signals  # noqa: F401 — рішення оператора за спором (ухвалюється в адмінці)
