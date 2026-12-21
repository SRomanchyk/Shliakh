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


LICENSE_CATEGORIES = ["A1", "A", "B1", "B", "C1", "C", "D1", "D", "BE", "C1E", "CE", "D1E", "DE", "T"]


def parse_categories(value: str) -> list[str]:
    return [c for c in re.split(r"[\s,;]+", (value or "").upper()) if c]


def validate_categories(value: str) -> None:
    unknown = [c for c in parse_categories(value) if c not in LICENSE_CATEGORIES]
    if unknown:
        raise ValidationError(
            f"Невідомі категорії: {', '.join(unknown)}. Можливі: {', '.join(LICENSE_CATEGORIES)}."
        )
    if not parse_categories(value):
        raise ValidationError("Вкажіть хоча б одну категорію.")
