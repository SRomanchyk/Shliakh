import re

from django.core.exceptions import ValidationError


def validate_company_code(value: str) -> None:
    """ЄДРПОУ юрособи — 8 цифр, РНОКПП ФОП — 10 цифр."""
    if not re.fullmatch(r"\d{8}|\d{10}", value or ""):
        raise ValidationError("Код має містити 8 цифр (ЄДРПОУ) або 10 цифр (РНОКПП для ФОП).")


def validate_vat_number(value: str) -> None:
    """Індивідуальний податковий номер платника ПДВ — 12 цифр (для ФОП — 10)."""
    if value and not re.fullmatch(r"\d{10}|\d{12}", value):
        raise ValidationError("ІПН платника ПДВ має містити 12 цифр (для ФОП — 10).")


def iban_is_valid(iban: str) -> bool:
    """Перевірка контрольної суми IBAN за стандартом ISO 13616 (mod 97)."""
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(digits) % 97 == 1


def validate_ua_iban(value: str) -> None:
    """Український IBAN: UA + 27 цифр, з правильною контрольною сумою."""
    if not value:
        return
    if not re.fullmatch(r"UA\d{27}", value):
        raise ValidationError("IBAN має виглядати так: UA і 27 цифр, без пробілів.")
    if not iban_is_valid(value):
        raise ValidationError("IBAN містить помилку: не збігається контрольна сума.")


MAX_SCAN_MB = 10


def validate_scan(file) -> None:
    """Скан-копія документа: PDF, JPG або PNG, до 10 МБ."""
    name = (getattr(file, "name", "") or "").lower()
    if not name.endswith((".pdf", ".jpg", ".jpeg", ".png")):
        raise ValidationError("Завантажте файл PDF, JPG або PNG.")
    if getattr(file, "size", 0) > MAX_SCAN_MB * 1024 * 1024:
        raise ValidationError(f"Файл більший за {MAX_SCAN_MB} МБ.")


def validate_ttn_prefix(value: str) -> None:
    """Префікс серії ТТН (хвиля 5): 1–10 великих літер (українських чи латинських) і цифр, без дефісів."""
    if value and not re.fullmatch(r"[A-ZА-ЯІЇЄҐ0-9]{1,10}", value):
        raise ValidationError("Префікс — від 1 до 10 великих літер і цифр, без пробілів і дефісів, напр. «ПКХП».")
