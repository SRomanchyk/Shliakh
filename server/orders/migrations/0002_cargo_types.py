"""Початковий довідник вантажів (стартовий сегмент: агро й продукти харчування)."""

from django.db import migrations

CARGO = [
    # (назва, потрібна температура, типовий кузов)
    ("Кукурудза", False, "grain"),
    ("Пшениця", False, "grain"),
    ("Ячмінь", False, "grain"),
    ("Соняшник", False, "grain"),
    ("Ріпак", False, "grain"),
    ("Соя", False, "grain"),
    ("Шрот, макуха", False, "grain"),
    ("Борошно", False, "tent"),
    ("Цукор", False, "tent"),
    ("Олія соняшникова (наливом)", False, "tank"),
    ("Олія фасована", False, "tent"),
    ("Овочі", True, "reefer"),
    ("Фрукти", True, "reefer"),
    ("Молочна продукція", True, "reefer"),
    ("М'ясо й птиця", True, "reefer"),
]


def add(apps, schema_editor):
    CargoType = apps.get_model("orders", "CargoType")
    for name, temp, body in CARGO:
        CargoType.objects.get_or_create(name=name, defaults={"needs_temperature": temp, "default_body": body})


def remove(apps, schema_editor):
    apps.get_model("orders", "CargoType").objects.filter(name__in=[c[0] for c in CARGO]).delete()


class Migration(migrations.Migration):
    dependencies = [("orders", "0001_initial")]
    operations = [migrations.RunPython(add, remove)]
