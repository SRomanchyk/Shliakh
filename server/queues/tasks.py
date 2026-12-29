"""Фонові задачі черги (Celery). Розклад — CELERY_BEAT_SCHEDULE["queue-timers"] у config/settings.py.

Без Redis розклад не працює (docs/celery.md); ту саму перевірку запускає команда `manage.py queue_timers`
(можна поставити в Планувальник Windows кожні 5 хв). «Не з'явився» додатково перевіряється «ліниво» —
щойно хтось відкриває чергу точки чи рейс. Повторний запуск безпечний: кожне сповіщення — лише раз.
"""

from celery import shared_task

from . import services


@shared_task(name="queues.tasks.run_queue_timers")
def run_queue_timers() -> dict:
    """Нагадування за 2 год до слоту, «машина запізнюється», «не з'явився», «почався простій»."""
    return services.run_timers()
