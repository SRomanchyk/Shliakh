# Окрема норма простою для завантаження й вивантаження (рішення 28.12.2026).
# Стара спільна норма (free_hours, idle_rate) стає нормою завантаження (перейменування),
# а для вивантаження копіюється з неї ж — наявні замовлення зберігають ті самі умови.

import django.core.validators
from decimal import Decimal
from django.db import migrations, models
from django.db.models import F


def copy_to_unloading(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    Order.objects.update(unloading_free_hours=F("loading_free_hours"), unloading_idle_rate=F("loading_idle_rate"))


def merge_back(apps, schema_editor):
    """Назад — у спільну норму йде норма завантаження (вивантаження втрачається, якщо вона інша)."""


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0007_merge_0006_list_indexes_0006_order_closing'),
    ]

    operations = [
        migrations.RenameField(model_name='order', old_name='free_hours', new_name='loading_free_hours'),
        migrations.RenameField(model_name='order', old_name='idle_rate', new_name='loading_idle_rate'),
        migrations.AlterField(
            model_name='order',
            name='loading_free_hours',
            field=models.DecimalField(decimal_places=1, default=Decimal('3'), help_text='Скільки годин машина стоїть на завантаженні без оплати', max_digits=4, validators=[django.core.validators.MinValueValidator(Decimal('0')), django.core.validators.MaxValueValidator(Decimal('72'))], verbose_name='безкоштовний час на завантаженні, год'),
        ),
        migrations.AlterField(
            model_name='order',
            name='loading_idle_rate',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), help_text='Оплата кожної години понад безкоштовний час; 0 — простій не оплачується', max_digits=8, validators=[django.core.validators.MinValueValidator(Decimal('0'))], verbose_name='ставка простою на завантаженні, грн/год'),
        ),
        migrations.AddField(
            model_name='order',
            name='unloading_free_hours',
            field=models.DecimalField(decimal_places=1, default=Decimal('3'), help_text='Скільки годин машина стоїть на вивантаженні (до приймання) без оплати', max_digits=4, validators=[django.core.validators.MinValueValidator(Decimal('0')), django.core.validators.MaxValueValidator(Decimal('72'))], verbose_name='безкоштовний час на вивантаженні, год'),
        ),
        migrations.AddField(
            model_name='order',
            name='unloading_idle_rate',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), help_text='Оплата кожної години понад безкоштовний час; 0 — простій не оплачується', max_digits=8, validators=[django.core.validators.MinValueValidator(Decimal('0'))], verbose_name='ставка простою на вивантаженні, грн/год'),
        ),
        migrations.RunPython(copy_to_unloading, merge_back),
    ]
