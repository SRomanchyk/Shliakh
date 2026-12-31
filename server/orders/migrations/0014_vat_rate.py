"""Ставка ПДВ вантажу (рішення 30.12.2026, хвиля 5): у довіднику вантажів (зернові й олійні — 14 %, решта — 20 %)
і в замовленні (підставляється з довідника, замовник може змінити). Старим замовленням — ставка з довідника;
у вже зафіксованих ТТН (ttn_data) нічого не змінюється."""

from django.db import migrations, models

VAT_CHOICES = [('20', '20 %'), ('14', '14 %'), ('7', '7 %'), ('0', '0 %'), ('none', 'без ПДВ')]
# Точний перелік звірити з бухгалтером (CLAUDE.md, хвиля 5).
GRAIN_OILSEED = ["Пшениця", "Кукурудза", "Ячмінь", "Соя", "Соняшник", "Ріпак"]


def fill(apps, schema_editor):
    CargoType = apps.get_model("orders", "CargoType")
    Order = apps.get_model("orders", "Order")
    CargoType.objects.filter(name__in=GRAIN_OILSEED).update(vat_rate="14")
    for c in CargoType.objects.all():
        Order.objects.filter(cargo_type=c, vat_rate="").update(vat_rate=c.vat_rate)


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0013_merge_0012_order_loading_hours_0012_own_fleet'),
    ]

    operations = [
        migrations.AddField(
            model_name='cargotype',
            name='vat_rate',
            field=models.CharField(choices=VAT_CHOICES, default='20', max_length=4, verbose_name='ставка ПДВ за замовчуванням'),
        ),
        migrations.AddField(
            model_name='order',
            name='vat_rate',
            field=models.CharField(blank=True, choices=VAT_CHOICES, help_text='Порожньо — ставка з довідника вантажів', max_length=4, verbose_name='ставка ПДВ вантажу'),
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
