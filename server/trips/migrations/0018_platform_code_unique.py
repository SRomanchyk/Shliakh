"""Код платформи рейсу — обов'язковий і унікальний (після заповнення в 0017)."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("trips", "0017_ttn_series")]

    operations = [
        migrations.AlterField(
            model_name="trip",
            name="platform_code",
            field=models.CharField(editable=False, max_length=16, unique=True, verbose_name="код платформи"),
        ),
    ]
