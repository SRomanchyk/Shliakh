"""Фонові задачі рейсів (Celery). Інфраструктуру Celery і розклад (beat) підключає config/celery.py (агент 7):
розклад викликає trips.tasks.expire_disputes кожні 15 хв.

Кожна задача лише викликає сервіс із trips/services.py, тож ту саму перевірку можна запустити без
Celery командою `manage.py dispute_deadlines`. Повторний запуск безпечний: сервіси змінюють лише
спори, у яких строк уже минув і стан ще не змінився.
"""

from celery import shared_task

from . import services


@shared_task(name="trips.tasks.escalate_overdue_disputes")
def escalate_overdue_disputes() -> int:
    """Друга сторона не відповіла на спір у строк (DISPUTE_RESPONSE_DAYS) — спір іде оператору."""
    return services.escalate_overdue_disputes()


@shared_task(name="trips.tasks.accept_overdue_decisions")
def accept_overdue_decisions() -> int:
    """Рішення оператора не заперечили у строк (DISPUTE_ACCEPTANCE_DAYS) — вважається прийнятим."""
    return services.accept_overdue_decisions()


@shared_task(name="trips.tasks.expire_disputes")
def expire_disputes() -> dict:
    """Вхідна задача розкладу (beat, кожні 15 хв): обидві перевірки строків спорів разом."""
    result = services.run_dispute_deadlines()
    # компенсації (задача 2.7): акт за рішенням оператора, не підписаний у строк, — прийнято мовчанням
    from .compensation import accept_overdue_settlements
    accept_overdue_settlements()
    return result
