"""Фонова задача: закрити запити на зміну рейсу, строк відповіді яких минув.

Розклад (наприклад, кожні 5 хв) налаштовує агент інфраструктури разом із Celery beat. Без розкладу
запити однаково закриваються «ліниво» — щойно хтось відкриє запити рейсу в кабінеті.
"""

from celery import shared_task

from .change_services import expire_overdue


@shared_task(name="trips.tasks_changes.expire_change_requests")
def expire_change_requests() -> int:
    return expire_overdue()
