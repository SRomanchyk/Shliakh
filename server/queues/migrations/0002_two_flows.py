"""Два потоки черги (рішення 29.12.2026): налаштування черги точки — окремо для «Приймання» (машини на
вивантаження) і «Відвантаження» (машини під завантаження).

Крок 1 — схема. Дані — 0003_two_flows_data, обмеження «один запис на потік» — 0004_two_flows_unique:
окремими міграціями, бо PostgreSQL не дозволяє ALTER TABLE в одній транзакції з щойно вставленими рядками.

Дані: графік, машин на годину, режим і обов'язковість запису точки переходять в ОБИДВА потоки, разом із
допуском запізнення й зупинкою приймання (якщо були) — щоб нічого не зламалось. Котрий потік у точки
працює, і далі визначає її призначення (Point.use). Поля черги в самій точці прибирає
points/0004_remove_queue_fields (після перенесення даних).

Машинам, що вже стоять у черзі запізнілими (late) чи без запису в точці з обов'язковим записом,
ставимо «простій від виклику» (idle_from_call) — простій їм рахувався й далі рахується від виклику.
"""

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models

import points.models


class Migration(migrations.Migration):

    dependencies = [
        ("points", "0003_shared_catalog_data"),
        ("queues", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="pointqueuesettings",
            options={"ordering": ["point", "side"], "verbose_name": "потік черги точки",
                     "verbose_name_plural": "потоки черги точок"},
        ),
        migrations.AlterField(
            model_name="pointqueuesettings",
            name="point",
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="queue_flows",
                                    to="points.point", verbose_name="точка"),
        ),
        migrations.AddField(
            model_name="pointqueuesettings",
            name="side",
            field=models.CharField(choices=[("loading", "Відвантаження"), ("unloading", "Приймання")], default="unloading",
                                   help_text="Приймання — машини на вивантаження; відвантаження — машини під завантаження",
                                   max_length=10, verbose_name="потік"),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="pointqueuesettings",
            name="schedule",
            field=models.JSONField(blank=True, default=dict,
                                   help_text='Порожньо — як графік роботи точки. Формат той самий: {"mon": [["08:00", "20:00"]], ...}',
                                   validators=[points.models.validate_schedule], verbose_name="графік потоку"),
        ),
        migrations.AddField(
            model_name="pointqueuesettings",
            name="throughput_per_hour",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True,
                help_text="Скільки машин потік обслуговує за годину: місткість слоту й орієнтовне очікування",
                validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(200)],
                verbose_name="машин на годину"),
        ),
        migrations.AddField(
            model_name="pointqueuesettings",
            name="queue_mode",
            field=models.CharField(choices=[("none", "Без черги"), ("live", "Жива черга"), ("slots", "Запис на час (слоти)")],
                                   default="none", max_length=8, verbose_name="режим черги"),
        ),
        migrations.AddField(
            model_name="pointqueuesettings",
            name="queue_required",
            field=models.BooleanField(
                default=False,
                help_text="Для режиму «Запис на час»: рейс без слоту не призначається; машина без запису стає в живу "
                          "чергу, простій їй — від виклику на заїзд",
                verbose_name="запис обов'язковий"),
        ),
        migrations.AddField(
            model_name="visit",
            name="idle_from_call",
            field=models.BooleanField(
                default=False,
                help_text="Запізнився понад допуск або приїхав без запису в потік з обов'язковим записом: простій "
                          "рахується від виклику на заїзд, а не від прибуття (таблиця 1.5). Ставиться при прибутті",
                verbose_name="простій від виклику"),
        ),
    ]
