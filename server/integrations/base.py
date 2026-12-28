"""Спільне для всіх адаптерів: помилки, читання налаштувань і вибір реалізації."""

import os

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string


class IntegrationError(Exception):
    """Зовнішній сервіс відмовив або недоступний. Текст — зрозумілий користувачу."""


class NotConnected(IntegrationError):
    """Сервіс ще не підключено (немає договору, ключів або справжньої реалізації)."""


def setting(name: str, default=None):
    """Значення налаштування: спершу з django.conf.settings, потім зі змінних середовища (.env).

    Так адаптер працює, навіть якщо змінну ще не оголошено в settings.py.
    """
    value = getattr(settings, name, None)
    if value in (None, ""):
        value = os.environ.get(name)
    return default if value in (None, "") else value


def require_setting(name: str, service: str) -> str:
    """Обов'язкове налаштування справжньої реалізації (ключ, адреса API).

    Якщо його немає, сервіс вважається не підключеним — без падіння всього сервера.
    """
    value = setting(name)
    if value in (None, ""):
        raise NotConnected(f"{service}: не задано налаштування {name}.")
    return value


def get_backend(service: str, backends: dict[str, str], default: str = "stub"):
    """Створити реалізацію сервісу за налаштуванням ``INTEGRATION_<SERVICE>_BACKEND``.

    ``backends`` — словник «коротка назва → шлях до класу». Можна вказати й повний шлях
    до власного класу (наприклад, для тестів).
    """
    name = str(setting(f"INTEGRATION_{service.upper()}_BACKEND", default)).strip()
    path = backends.get(name.lower(), name if "." in name else None)
    if path is None:
        known = ", ".join(sorted(backends))
        raise ImproperlyConfigured(
            f"INTEGRATION_{service.upper()}_BACKEND={name!r}: невідома реалізація. Можливі: {known}."
        )
    return import_string(path)()
