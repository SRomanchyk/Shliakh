"""Фонові задачі трекінгу (Celery, config/celery.py). Розклад — CELERY_BEAT_SCHEDULE у config/settings.py."""

import logging

from celery import shared_task

from .alerts import check_no_gps as _check_no_gps

logger = logging.getLogger(__name__)


@shared_task(name="tracking.tasks.check_no_gps")
def check_no_gps() -> int:
    """Тривога «немає GPS понад N год у дорозі» (tracking/alerts.py). Повертає кількість тривог."""
    alerted = _check_no_gps()
    if alerted:
        logger.info("Тривога «немає GPS»: %s", ", ".join(t.ttn_number for t in alerted))
    return len(alerted)
