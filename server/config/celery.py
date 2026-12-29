"""Фонові задачі (Celery). Простими словами — docs/celery.md.

Два режими:
- CELERY_BROKER_URL не задано (ноутбук без Redis, тести) — задачі виконуються одразу, у тому самому процесі
  (task_always_eager). Worker і beat не потрібні; розкладу немає — періодичні перевірки не запускаються.
- CELERY_BROKER_URL задано (наприклад redis://localhost:6379/0) — задачі йдуть у чергу Redis, їх виконує
  окремий процес worker, а розклад (beat) запускає періодичні перевірки.

Задачі з запиту ставимо через enqueue(): якщо Redis недоступний, задача виконується на місці, а в журналі
з'являється зрозуміле повідомлення — запит не падає.
"""

import logging
import os
from pathlib import Path

from celery import Celery, signals
from celery.beat import PersistentScheduler

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

logger = logging.getLogger('config.celery')

app = Celery('shliakh')
# Усі налаштування Celery — у config/settings.py з префіксом CELERY_ (CELERY_BROKER_URL → broker_url).
app.config_from_object('django.conf:settings', namespace='CELERY')
# Задачі шукаємо в модулях tasks.py кожного застосунку і ще в trips/tasks_changes.py (запити на зміну).
# Модуля немає — не помилка: Celery його просто пропускає.
app.autodiscover_tasks()
app.autodiscover_tasks(related_name='tasks_changes')


def broker_enabled() -> bool:
    """Чи задано чергу (Redis). Без неї задачі виконуються одразу в процесі сервера."""
    from django.conf import settings

    return bool(getattr(settings, 'CELERY_BROKER_URL', ''))


# Помилки з'єднання з чергою: Redis не запущено, не та адреса, мережа.
def _connection_errors() -> tuple:
    errors = [OSError, ConnectionError]
    try:
        from kombu.exceptions import OperationalError

        errors.append(OperationalError)
    except ImportError:  # pragma: no cover
        pass
    try:
        import redis.exceptions

        errors.append(redis.exceptions.ConnectionError)
        errors.append(redis.exceptions.TimeoutError)
    except ImportError:  # pragma: no cover
        pass
    return tuple(errors)


CONNECTION_ERRORS = _connection_errors()


def enqueue(task, *args, **kwargs):
    """Поставити задачу в чергу з запиту так, щоб запит не впав.

    Без черги (eager) — задача виконується одразу. Черга задана, але недоступна — пишемо в журнал
    і виконуємо задачу на місці (у тому самому запиті): дія користувача не губиться, лише запит
    відповідає трохи довше. Помилка самої задачі в цьому разі записується в журнал і запит не ламає.
    """
    try:
        return task.apply_async(args=args, kwargs=kwargs)
    except CONNECTION_ERRORS as exc:
        logger.error(
            'Черга фонових задач (Redis) недоступна: %s. Задачу «%s» виконано одразу в запиті. '
            'Перевірте, чи запущено Redis (Memurai) — docs/celery.md.', exc.__class__.__name__, task.name,
        )
        result = task.apply(args=args, kwargs=kwargs)
        if result.failed():
            logger.error('Задача «%s», виконана на місці, завершилася помилкою: %r', task.name, result.result)
        return result


def broker_status() -> str:
    """Стан черги для /api/health/: 'ok', 'disabled' (не задано — задачі виконуються одразу) або 'unavailable'."""
    from django.conf import settings

    if not broker_enabled():
        return 'disabled'
    try:
        with app.connection_for_write(url=settings.CELERY_BROKER_URL, connect_timeout=2) as conn:
            conn.ensure_connection(max_retries=1, interval_start=0, interval_step=0, timeout=2)
        return 'ok'
    except Exception:  # noqa: BLE001 — будь-яка проблема з'єднання — «недоступна»; подробиці не віддаємо
        logger.warning('Перевірка стану: черга фонових задач (Redis) недоступна.')
        return 'unavailable'


def available_schedule(schedule: dict, registered) -> dict:
    """Лишити в розкладі лише задачі, які справді є. Задачі агентів, яких ще немає (не злиті),
    пропускаємо з попередженням у журналі — beat не падає."""
    result = {}
    for name, entry in schedule.items():
        if entry.get('task') in registered:
            result[name] = entry
        else:
            logger.warning('Розклад: задачі «%s» (%s) немає — пункт пропущено.', entry.get('task'), name)
    return result


class SafeScheduler(PersistentScheduler):
    """Звичайний розклад Celery, який пропускає пункти з відсутніми задачами й сам створює папку
    для файлу стану (CELERY_BEAT_SCHEDULE_FILENAME)."""

    def __init__(self, *args, **kwargs):
        filename = kwargs.get('schedule_filename') or self._default_filename(kwargs.get('app'))
        if filename:
            Path(filename).parent.mkdir(parents=True, exist_ok=True)
        super().__init__(*args, **kwargs)

    @staticmethod
    def _default_filename(app_):
        conf = (app_ or app).conf
        return conf.beat_schedule_filename

    def setup_schedule(self):
        self.app.loader.import_default_modules()
        self.app.conf.beat_schedule = available_schedule(dict(self.app.conf.beat_schedule), self.app.tasks)
        super().setup_schedule()


def _refuse_without_broker(process: str):
    if not broker_enabled():
        message = (f'CELERY_BROKER_URL не задано: фонові задачі виконуються одразу в сервері, {process} не '
                   'потрібен. Щоб увімкнути чергу, встановіть Redis (Memurai) і додайте CELERY_BROKER_URL у .env '
                   '(docs/celery.md).')
        logger.error(message)
        raise SystemExit(message)


@signals.worker_init.connect
def _worker_needs_broker(**kwargs):
    _refuse_without_broker('worker')


@signals.beat_init.connect
def _beat_needs_broker(**kwargs):
    _refuse_without_broker('beat')
