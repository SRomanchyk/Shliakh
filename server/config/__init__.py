# Фонові задачі: Celery-застосунок завантажується разом із Django, щоб задачі (@shared_task) знали, куди
# ставитися (config/celery.py, docs/celery.md).
from .celery import app as celery_app

__all__ = ('celery_app',)
