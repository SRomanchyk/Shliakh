"""Два потоки черги, крок 3 — один запис на потік точки."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("queues", "0003_two_flows_data"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="pointqueuesettings",
            constraint=models.UniqueConstraint(fields=("point", "side"), name="queue_flow_one_per_side"),
        ),
    ]
