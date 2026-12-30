from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    """Адаптери зовнішніх сервісів і фундамент зв'язку з обліковими системами клієнтів
    (зовнішні коди, ключі API, події для зовнішніх систем)."""

    name = 'integrations'
    verbose_name = 'Інтеграції з обліковими системами'
