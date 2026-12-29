"""Фонові задачі (config/celery.py): режим без черги, розклад, health без Redis."""

from unittest import mock

from celery.beat import ScheduleEntry
from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from kombu.exceptions import OperationalError

from config import celery as celery_conf
from config.celery import app, available_schedule, broker_status, enqueue


@app.task(name="ops.test_celery.add")
def add(a, b):
    return a + b


class EagerModeTests(SimpleTestCase):
    def test_eager_when_no_broker(self):
        # Тести (і ноутбук без Redis) — без черги: задачі виконуються одразу в процесі.
        with override_settings(CELERY_BROKER_URL=""):
            self.assertFalse(celery_conf.broker_enabled())
        if not settings.CELERY_BROKER_URL:
            self.assertTrue(app.conf.task_always_eager)

    def test_delay_runs_in_process(self):
        before = app.conf.task_always_eager
        app.conf.task_always_eager = True
        try:
            self.assertEqual(add.delay(2, 3).get(), 5)
            self.assertEqual(enqueue(add, 4, 5).get(), 9)
        finally:
            app.conf.task_always_eager = before

    def test_enqueue_falls_back_when_broker_down(self):
        """Черга задана, але Redis не відповідає: задача виконується на місці, у журналі — пояснення."""
        with mock.patch.object(add, "apply_async", side_effect=OperationalError("Connection refused")), \
                self.assertLogs("config.celery", level="ERROR") as logs:
            result = enqueue(add, 1, 1)
        self.assertEqual(result.get(), 2)
        self.assertIn("недоступна", logs.output[0])

    def test_worker_refuses_without_broker(self):
        with override_settings(CELERY_BROKER_URL=""), self.assertRaises(SystemExit), \
                self.assertLogs("config.celery", level="ERROR"):
            celery_conf._worker_needs_broker()


class ScheduleTests(SimpleTestCase):
    # Автопошук задач запускає Django-перевірки Celery (DjangoFixup), а вони можуть прочитати версію
    # PostgreSQL; без цього тест падає залежно від порядку запуску. Лише читання.
    databases = {"default"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app.loader.import_default_modules()  # автопошук задач, як під час запуску worker і beat

    def test_schedule_loads(self):
        app.loader.import_default_modules()
        schedule = available_schedule(dict(settings.CELERY_BEAT_SCHEDULE), app.tasks)
        self.assertIn("tracking-no-gps", schedule)
        for name, entry in schedule.items():
            self.assertIn(entry["task"], app.tasks)
            ScheduleEntry(name=name, app=app, **entry).is_due()  # розклад розбирається без помилок

    def test_missing_tasks_are_skipped(self):
        """Задачі агентів, яких ще немає, не валять beat — пункт пропускається з попередженням."""
        schedule = {
            "real": {"task": "tracking.tasks.check_no_gps", "schedule": 60},
            "missing": {"task": "trips.tasks.not_yet_merged", "schedule": 60},
        }
        app.loader.import_default_modules()
        with self.assertLogs("config.celery", level="WARNING") as logs:
            result = available_schedule(schedule, app.tasks)
        self.assertEqual(list(result), ["real"])
        self.assertIn("trips.tasks.not_yet_merged", logs.output[0])

    def test_backup_only_when_enabled(self):
        self.assertIn("ops.tasks.daily_backup", app.tasks)
        if not settings.BACKUP_SCHEDULE_ENABLED:
            self.assertNotIn("daily-backup", settings.CELERY_BEAT_SCHEDULE)

    def test_safe_scheduler_creates_dir_and_filters(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            filename = str(Path(tmp) / "sub" / "celerybeat-schedule")
            original = dict(app.conf.beat_schedule)
            app.conf.beat_schedule = {
                **original, "missing": {"task": "trips.tasks.not_yet_merged", "schedule": 60},
            }
            try:
                with self.assertLogs("config.celery", level="WARNING"):
                    scheduler = celery_conf.SafeScheduler(app=app, schedule_filename=filename, lazy=False)
                self.assertIn("tracking-no-gps", scheduler.schedule)
                self.assertNotIn("missing", scheduler.schedule)
                scheduler.close()
            finally:
                app.conf.beat_schedule = original


class HealthBrokerTests(TestCase):
    @override_settings(CELERY_BROKER_URL="")
    def test_disabled_without_broker(self):
        self.assertEqual(broker_status(), "disabled")
        body = self.client.get("/api/health/").json()
        self.assertEqual(body["broker"], "disabled")

    @override_settings(CELERY_BROKER_URL="redis://127.0.0.1:1/0")
    def test_unavailable_redis_does_not_break_health(self):
        with self.assertLogs("config.celery", level="WARNING"):
            response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["broker"], "unavailable")
        self.assertNotIn("127.0.0.1", response.content.decode())

    @override_settings(CELERY_BROKER_URL="redis://localhost:6379/0")
    def test_ok_when_broker_answers(self):
        with mock.patch.object(app, "connection_for_write") as conn:
            self.assertEqual(broker_status(), "ok")
        conn.assert_called_once()

    def test_broker_check_crash_is_contained(self):
        with mock.patch("ops.views.broker_status", side_effect=RuntimeError("boom")):
            response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["broker"], "unavailable")
