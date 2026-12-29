from django.apps import AppConfig


class PointsConfig(AppConfig):
    name = 'points'
    verbose_name = 'Точки завантаження й вивантаження'

    def ready(self):
        from . import signals  # noqa: F401 — зв'язки компаній з точками після збереження замовлення
