from django.apps import AppConfig


class OpsConfig(AppConfig):
    """Службове: резервні копії, перевірка стану сервера, номер запиту в журналі. Без моделей."""

    name = 'ops'
    verbose_name = 'Службове'
