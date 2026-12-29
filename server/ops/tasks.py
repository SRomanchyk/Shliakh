"""Службові фонові задачі (Celery). Розклад — CELERY_BEAT_SCHEDULE у config/settings.py."""

from io import StringIO

from celery import shared_task
from django.core.management import call_command


@shared_task(name="ops.tasks.daily_backup")
def daily_backup() -> str:
    """Щоденна резервна копія (manage.py backup). У розкладі лише з BACKUP_SCHEDULE_ENABLED=True —
    на ноутбуці копію запускає Планувальник Windows (docs/backup.md)."""
    out = StringIO()
    call_command("backup", stdout=out, stderr=out)
    return out.getvalue()[-2000:]
