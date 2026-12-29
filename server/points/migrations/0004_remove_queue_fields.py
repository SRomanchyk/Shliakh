"""Два потоки черги: машин на годину, режим черги й обов'язковий запис переїхали в потоки черги точки
(queues.PointQueueSettings, міграція queues/0003_two_flows_data переносить дані)."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("points", "0003_shared_catalog_data"),
        ("queues", "0003_two_flows_data"),
    ]

    operations = [
        migrations.RemoveField(model_name="point", name="throughput_per_hour"),
        migrations.RemoveField(model_name="point", name="queue_mode"),
        migrations.RemoveField(model_name="point", name="queue_required"),
    ]
