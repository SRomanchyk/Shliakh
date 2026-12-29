"""Фонові задачі сповіщень. Без Redis виконуються одразу (config/celery.py)."""

from celery import shared_task


@shared_task(name="notifications.tasks.send_driver_push")
def send_driver_push(notice_id: int) -> int:
    """Push водію (notifications/driver.py). Мережеві збої push-сервісу задачу не валять."""
    from .driver import push_notice

    return push_notice(notice_id)
