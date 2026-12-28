# Рахунок: окремий рядок простою на вивантаженні (у кожної точки своя ставка) і знімок реквізитів
# сторін на момент виставлення (рішення 28.12.2026).
# Для наявних рахунків знімок заповнюється з поточних реквізитів компаній і налаштувань платформи —
# точніших даних немає; надалі він фіксується при створенні рахунку.

import os
from decimal import Decimal

from django.conf import settings
from django.db import migrations, models

# Ті самі назви, що в billing/invoices.py (PLATFORM_FIELDS); тут копія, щоб міграція не залежала від коду.
PLATFORM_FIELDS = {
    "PLATFORM_LEGAL_NAME": "name",
    "PLATFORM_CODE": "code",
    "PLATFORM_ADDRESS": "address",
    "PLATFORM_IBAN": "iban",
    "PLATFORM_BANK": "bank",
    "PLATFORM_VAT_NUMBER": "vat_number",
}


def _setting(name):
    value = getattr(settings, name, None)
    if value in (None, ""):
        value = os.environ.get(name, "")
    return str(value).strip()


def _platform():
    data = {field: _setting(env) for env, field in PLATFORM_FIELDS.items()}
    data["vat_payer"] = _setting("PLATFORM_VAT_PAYER").lower() in ("1", "true", "yes", "так")
    return data


def _company(c):
    # Історична модель не має __str__ компанії — повторюємо його тут (companies.Company.__str__).
    name = f"ФОП {c.name}" if c.legal_form == "ФОП" else f"{c.legal_form} «{c.name}»"
    return {"name": name, "code": c.code, "vat_number": c.vat_number, "address": c.legal_address,
            "iban": c.iban, "bank": c.bank_name, "vat_payer": c.is_vat_payer}


def fill_snapshots(apps, schema_editor):
    Invoice = apps.get_model("billing", "Invoice")
    platform = None
    for inv in Invoice.objects.select_related("issuer", "payer").iterator():
        if inv.issuer_id:
            issuer = _company(inv.issuer)
        else:
            platform = platform or _platform()
            issuer = dict(platform)
        Invoice.objects.filter(pk=inv.pk).update(issuer_details=issuer, payer_details=_company(inv.payer))


class Migration(migrations.Migration):

    dependencies = [
        ('billing', '0003_idle_time'),
        ('companies', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='invoice',
            name='idle_description',
            field=models.CharField(blank=True, editable=False, max_length=300, verbose_name='простій на завантаженні: найменування'),
        ),
        migrations.AlterField(
            model_name='invoice',
            name='idle_hours',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), editable=False, max_digits=7, verbose_name='простій на завантаженні, год'),
        ),
        migrations.AlterField(
            model_name='invoice',
            name='idle_price',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), editable=False, max_digits=10, verbose_name='ставка простою на завантаженні, грн/год'),
        ),
        migrations.AlterField(
            model_name='invoice',
            name='idle_total',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), editable=False, max_digits=12, verbose_name='сума простою на завантаженні, грн'),
        ),
        migrations.AddField(
            model_name='invoice',
            name='unloading_idle_description',
            field=models.CharField(blank=True, editable=False, max_length=300, verbose_name='простій на вивантаженні: найменування'),
        ),
        migrations.AddField(
            model_name='invoice',
            name='unloading_idle_hours',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), editable=False, max_digits=7, verbose_name='простій на вивантаженні, год'),
        ),
        migrations.AddField(
            model_name='invoice',
            name='unloading_idle_price',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), editable=False, max_digits=10, verbose_name='ставка простою на вивантаженні, грн/год'),
        ),
        migrations.AddField(
            model_name='invoice',
            name='unloading_idle_total',
            field=models.DecimalField(decimal_places=2, default=Decimal('0'), editable=False, max_digits=12, verbose_name='сума простою на вивантаженні, грн'),
        ),
        migrations.AddField(
            model_name='invoice',
            name='issuer_details',
            field=models.JSONField(blank=True, default=dict, editable=False, verbose_name='реквізити виставника (знімок)'),
        ),
        migrations.AddField(
            model_name='invoice',
            name='payer_details',
            field=models.JSONField(blank=True, default=dict, editable=False, verbose_name='реквізити платника (знімок)'),
        ),
        migrations.RunPython(fill_snapshots, migrations.RunPython.noop),
    ]
