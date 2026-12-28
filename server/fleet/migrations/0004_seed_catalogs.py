"""Початкові значення довідників (ОП-4) і перенесення наявних даних.

Поля «тип кузова» й «категорії» й надалі зберігають ті самі коди, тому самі записи не змінюються.
Міграція лише заповнює довідники: стандартні значення + будь-який код, що вже трапляється в базі
(щоб жоден наявний причіп, замовлення чи водій не став «невідомим»).
"""

import re

from django.db import migrations

BODIES = [
    ("grain", "Зерновоз"),
    ("tent", "Тент"),
    ("reefer", "Рефрижератор"),
    ("tank", "Цистерна"),
    ("flatbed", "Бортовий"),
]

CATEGORIES = [
    ("A1", "A1 — мопеди й легкі мотоцикли"),
    ("A", "A — мотоцикли"),
    ("B1", "B1 — квадроцикли й трицикли"),
    ("B", "B — легкові й вантажні до 3500 кг"),
    ("C1", "C1 — вантажні від 3500 до 7500 кг"),
    ("C", "C — вантажні понад 3500 кг"),
    ("D1", "D1 — автобуси до 16 місць"),
    ("D", "D — автобуси"),
    ("BE", "BE — категорія B з причепом"),
    ("C1E", "C1E — категорія C1 з причепом"),
    ("CE", "CE — категорія C з причепом або напівпричепом"),
    ("D1E", "D1E — категорія D1 з причепом"),
    ("DE", "DE — категорія D з причепом"),
    ("T", "T — трамваї й тролейбуси"),
]


def seed(apps, schema_editor):
    BodyType = apps.get_model("fleet", "BodyType")
    LicenseCategory = apps.get_model("fleet", "LicenseCategory")
    Trailer = apps.get_model("fleet", "Trailer")
    Driver = apps.get_model("fleet", "Driver")
    Order = apps.get_model("orders", "Order")
    CargoType = apps.get_model("orders", "CargoType")

    for i, (code, name) in enumerate(BODIES, start=1):
        BodyType.objects.get_or_create(code=code, defaults={"name": name, "sort_order": i * 10})
    used = set(Trailer.objects.values_list("body", flat=True))
    used |= set(Order.objects.values_list("body", flat=True))
    used |= set(CargoType.objects.values_list("default_body", flat=True))
    for code in sorted(c for c in used if c):
        # Код, якого немає серед стандартних: лишаємо як є, назву оператор уточнить в адмінці.
        BodyType.objects.get_or_create(code=code, defaults={"name": code, "sort_order": 900})

    for i, (code, name) in enumerate(CATEGORIES, start=1):
        LicenseCategory.objects.get_or_create(code=code, defaults={"name": name, "sort_order": i * 10})
    used = set()
    for value in Driver.objects.values_list("license_categories", flat=True):
        used |= {c for c in re.split(r"[\s,;]+", (value or "").upper()) if c}
    for code in sorted(c for c in used if len(c) <= 5):
        LicenseCategory.objects.get_or_create(code=code, defaults={"name": code, "sort_order": 900})


class Migration(migrations.Migration):

    dependencies = [
        ("fleet", "0003_catalogs"),
        ("orders", "0003_catalogs"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
