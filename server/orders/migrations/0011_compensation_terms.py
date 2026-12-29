"""Компенсації (задача 2.7): норма убутку й похибка ваг у замовленні, ціна вантажу обов'язкова для
зерна й олійних, вага для фрахту за тонну.

Старі замовлення лишаються «за вагою на вивантаженні» (як рахувалося досі), нові — «за меншою з двох ваг» (ПС-14).
"""

from decimal import Decimal

import django.core.validators
from django.db import migrations, models

# ПС-13: ціна вантажу обов'язкова для зерна й олійних (довідник з міграції 0002)
PRICE_REQUIRED = ["Кукурудза", "Пшениця", "Ячмінь", "Соняшник", "Ріпак", "Соя"]


def mark_price_required(apps, schema_editor):
    apps.get_model("orders", "CargoType").objects.filter(name__in=PRICE_REQUIRED).update(price_required=True)


class Migration(migrations.Migration):
    dependencies = [("orders", "0010_merge_wave_d1")]

    operations = [
        migrations.AddField(
            model_name="cargotype",
            name="natural_loss_percent",
            field=models.DecimalField(
                decimal_places=3, default=Decimal("0.5"), max_digits=5,
                validators=[django.core.validators.MinValueValidator(Decimal("0")),
                            django.core.validators.MaxValueValidator(Decimal("5"))],
                verbose_name="норма природного убутку за замовчуванням, %"),
        ),
        migrations.AddField(
            model_name="cargotype",
            name="price_required",
            field=models.BooleanField(
                default=False, help_text="Без ціни вантажу замовлення не опублікувати: потрібна для компенсації недостачі",
                verbose_name="ціна вантажу обов'язкова"),
        ),
        migrations.AddField(
            model_name="order",
            name="natural_loss_percent",
            field=models.DecimalField(
                blank=True, decimal_places=3, help_text="Порожньо — норма з довідника вантажів", max_digits=5,
                null=True,
                validators=[django.core.validators.MinValueValidator(Decimal("0")),
                            django.core.validators.MaxValueValidator(Decimal("5"))],
                verbose_name="норма природного убутку, %"),
        ),
        migrations.AddField(
            model_name="order",
            name="scale_tolerance_percent",
            field=models.DecimalField(
                decimal_places=3, default=Decimal("0"),
                help_text="Додається до норми убутку: недостача в межах суми не компенсується", max_digits=5,
                validators=[django.core.validators.MinValueValidator(Decimal("0")),
                            django.core.validators.MaxValueValidator(Decimal("2"))],
                verbose_name="допустима похибка ваг, %"),
        ),
        # спершу — як рахувалося досі (для наявних замовлень), потім — новий типовий вибір
        migrations.AddField(
            model_name="order",
            name="freight_weight",
            field=models.CharField(
                choices=[("min", "за меншою з двох ваг (завантаження чи вивантаження)"),
                         ("unloaded", "за вагою на вивантаженні"), ("loaded", "за вагою на завантаженні")],
                default="unloaded", max_length=8, verbose_name="фрахт за тонну — за вагою"),
        ),
        migrations.AlterField(
            model_name="order",
            name="freight_weight",
            field=models.CharField(
                choices=[("min", "за меншою з двох ваг (завантаження чи вивантаження)"),
                         ("unloaded", "за вагою на вивантаженні"), ("loaded", "за вагою на завантаженні")],
                default="min", max_length=8, verbose_name="фрахт за тонну — за вагою"),
        ),
        migrations.RunPython(mark_price_required, migrations.RunPython.noop),
    ]
