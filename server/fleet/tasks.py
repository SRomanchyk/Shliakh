"""Фонові задачі автопарку (Celery). Розклад — CELERY_BEAT_SCHEDULE у config/settings.py."""

from celery import shared_task


@shared_task(name="fleet.tasks.daily_doc_checks")
def daily_doc_checks() -> dict:
    """Щоденна перевірка документів ТЗ і водіїв: позначки для оператора й нагадування перевізникам
    про строки (за 30 і 7 днів). Без Redis — `manage.py check_fleet_docs` (Планувальник Windows)."""
    from .doc_checks import run_all

    return run_all()
