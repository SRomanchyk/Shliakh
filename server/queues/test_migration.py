"""Міграція «два потоки черги» (queues/0002_two_flows + points/0004_remove_queue_fields): налаштування черги
точки переходять в обидва потоки разом із допуском і зупинкою; запізнілі й «без запису в точці з
обов'язковим записом» отримують «простій від виклику»."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

BEFORE = [("queues", "0001_initial"), ("points", "0003_shared_catalog_data")]
AFTER = [("queues", "0004_two_flows_unique"), ("points", "0004_remove_queue_fields")]


class TwoFlowsMigrationTests(TransactionTestCase):
    serialized_rollback = True  # інші тести після цього бачать дані з міграцій (КАТОТТГ тощо)

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        self.migrate(executor_leaf())
        super().tearDown()

    def test_settings_copied_to_both_flows(self):
        apps = self.migrate(BEFORE)
        Point = apps.get_model("points", "Point")
        Settings = apps.get_model("queues", "PointQueueSettings")
        base = {"kind": "elevator", "lat": "49.1", "lng": "33.4", "contact_name": "К", "contact_phone": "+380",
                "hours": "цілодобово", "address": "Кременчук"}
        mill = Point.objects.create(name="Млин", use="both", throughput_per_hour=5, queue_mode="slots",
                                    queue_required=True, **base)
        port = Point.objects.create(name="Порт", use="unloading", queue_mode="live", **base)
        Settings.objects.create(point=mill, late_tolerance_min=50, pause_reason="ваги", paused_at="2026-12-29T10:00Z")

        apps = self.migrate(AFTER)
        Flow = apps.get_model("queues", "PointQueueSettings")
        flows = {(f.point_id, f.side): f for f in Flow.objects.all()}
        self.assertEqual(len(flows), 4)  # по два потоки на кожну точку
        for side in ("loading", "unloading"):
            f = flows[(mill.pk, side)]
            self.assertEqual((f.throughput_per_hour, f.queue_mode, f.queue_required, f.late_tolerance_min,
                              f.pause_reason, f.schedule), (5, "slots", True, 50, "ваги", {}))
            self.assertEqual(flows[(port.pk, side)].queue_mode, "live")
        self.assertNotIn("queue_mode", [f.name for f in apps.get_model("points", "Point")._meta.get_fields()])


def executor_leaf():
    executor = MigrationExecutor(connection)
    return executor.loader.graph.leaf_nodes()
