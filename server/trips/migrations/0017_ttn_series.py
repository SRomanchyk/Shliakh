"""Нумерація ТТН (рішення 30.12.2026, хвиля 5): лічильник ТТН відправника на рік і код платформи рейсу.
Старі рейси зберігають свій № ТТН («1042/03»); код платформи отримують усі."""

import base64
import secrets

import django.db.models.deletion
from django.db import migrations, models


def fill_codes(apps, schema_editor):
    Trip = apps.get_model("trips", "Trip")
    used = set()
    for trip in Trip.objects.filter(platform_code__isnull=True).only("pk"):
        while True:
            raw = base64.b32encode(secrets.token_bytes(5)).decode()
            code = f"SHL-{raw[:4]}-{raw[4:]}"
            if code not in used:
                break
        used.add(code)
        Trip.objects.filter(pk=trip.pk).update(platform_code=code)


class Migration(migrations.Migration):

    dependencies = [
        ("companies", "0005_roles_sign"),
        ("trips", "0016_review_criteria"),
    ]

    operations = [
        migrations.CreateModel(
            name="TtnCounter",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("year", models.PositiveSmallIntegerField(verbose_name="рік")),
                ("last", models.PositiveIntegerField(default=0, verbose_name="останній виданий номер")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="ttn_counters",
                                              to="companies.company", verbose_name="вантажовідправник")),
            ],
            options={
                "verbose_name": "лічильник ТТН",
                "verbose_name_plural": "лічильники ТТН",
                "constraints": [models.UniqueConstraint(fields=("company", "year"), name="ttn_counter_company_year")],
            },
        ),
        migrations.AddField(
            model_name="trip",
            name="platform_code",
            field=models.CharField(editable=False, max_length=16, null=True, verbose_name="код платформи"),
        ),
        migrations.RunPython(fill_codes, migrations.RunPython.noop),
    ]
