import re

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator

# Скани документів: PDF або фото
scan_validator = FileExtensionValidator(["pdf", "jpg", "jpeg", "png"])

# На номерних знаках України лише літери, однакові в кирилиці й латиниці.
# Зберігаємо латиницею, щоб «ВН» і «BH» вважалися одним номером.
_CYR_TO_LAT = str.maketrans("АВЕІКМНОРСТХ", "ABEIKMHOPCTX")


def normalize_plate(value: str) -> str:
    """'вн 2731 ек' → 'BH2731EK'."""
    return re.sub(r"[\s\-]", "", (value or "").upper()).translate(_CYR_TO_LAT)


def validate_plate(value: str) -> None:
    if not re.fullmatch(r"[A-Z0-9]{4,10}", normalize_plate(value)):
        raise ValidationError(
            "Держномер: латинські або кириличні літери й цифри, наприклад ВН 2731 ЕК."
        )


def validate_vin(value: str) -> None:
    """VIN: 17 символів, без літер I, O, Q."""
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", (value or "").upper()):
        raise ValidationError("VIN має 17 символів: латинські літери (крім I, O, Q) і цифри.")


# Початкові значення довідника категорій (ОП-4). Повний перелік — у таблиці LicenseCategory,
# її веде оператор в адмінці; цей список лише засіває таблицю й діє, поки її ще не створено.
INITIAL_LICENSE_CATEGORIES = [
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
LICENSE_CATEGORIES = [code for code, _ in INITIAL_LICENSE_CATEGORIES]


def parse_categories(value: str) -> list[str]:
    return [c for c in re.split(r"[\s,;]+", (value or "").upper()) if c]


def validate_categories(value: str) -> None:
    """Кожна категорія має бути в довіднику оператора."""
    from .models import LicenseCategory, catalog_entries  # моделі імпортують цей модуль

    entries = catalog_entries(LicenseCategory)
    unknown = [c for c in parse_categories(value) if c not in {code for code, _, _ in entries}]
    if unknown:
        allowed = [code for code, _, active in entries if active]
        raise ValidationError(
            f"Невідомі категорії: {', '.join(unknown)}. Можливі: {', '.join(allowed)}."
        )
    if not parse_categories(value):
        raise ValidationError("Вкажіть хоча б одну категорію.")
