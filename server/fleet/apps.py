from django.apps import AppConfig


class FleetConfig(AppConfig):
    name = 'fleet'
    verbose_name = 'Автопарк'

    def ready(self):
        # Документи ТЗ: автоматична перевірка при збереженні тягача, причепа чи водія (fleet/doc_checks.py)
        from . import doc_checks  # noqa: F401
