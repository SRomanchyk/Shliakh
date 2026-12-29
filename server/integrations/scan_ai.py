"""ШІ-перевірка сканів документів ТЗ і водіїв (рішення 28.12.2026, «Документи на ТЗ»).

Налаштування: ``INTEGRATION_SCAN_AI_BACKEND`` = ``stub`` (за замовчуванням) | ``external``.

Зараз — заглушка: жодних зовнішніх викликів, відповідь «не перевірено ШІ». Справжня перевірка — лише після
відповіді юриста про передачу персональних даних (скани посвідчень, свідоцтв) за кордон
(``docs/questions-lawyer.md``). ШІ лише позначає можливу проблему (``ScanMark``) — рішення ухвалює оператор:
позначки стають автоматичними позначками ``FleetFlag`` з кодом ``ai_remark`` (fleet/doc_checks.py).

Точка підключення: клас ``ExternalScanCheck`` — прочитати скан, порівняти з даними, які вніс перевізник
(``expected``: держномер, VIN, номер свідоцтва, строк), і повернути позначки.
"""

from dataclasses import dataclass, field

from .base import NotConnected, get_backend, require_setting


@dataclass(frozen=True)
class ScanMark:
    """Одна позначка ШІ: що саме не так. Не рішення — підказка оператору."""
    field: str          # напр. "plate", "vin", "valid_to", "readability"
    message: str        # зрозумілий текст українською


@dataclass(frozen=True)
class ScanCheckResult:
    checked: bool                 # False — ШІ скан не перевіряв (заглушка, сервіс недоступний)
    provider: str
    marks: tuple[ScanMark, ...] = field(default_factory=tuple)
    message: str = ""


class ScanChecker:
    """Інтерфейс перевірки скану."""

    name = "base"

    def check_scan(self, file, doc_kind: str, expected: dict) -> ScanCheckResult:  # pragma: no cover
        """file — FieldFile скану; doc_kind — "reg_cert" | "ownership" | "license";
        expected — що вніс перевізник (для порівняння з текстом на скані)."""
        raise NotImplementedError


NOT_CHECKED = "Не перевірено ШІ: перевірку сканів ще не підключено."


class StubScanCheck(ScanChecker):
    name = "stub"

    def check_scan(self, file, doc_kind: str, expected: dict) -> ScanCheckResult:
        return ScanCheckResult(checked=False, provider=self.name, message=NOT_CHECKED)


class ExternalScanCheck(ScanChecker):
    """Місце для справжнього сервісу. Знадобиться ``SCAN_AI_API_KEY`` і позитивна відповідь юриста."""

    name = "external"

    def __init__(self):
        self.key = require_setting("SCAN_AI_API_KEY", "ШІ-перевірка сканів")

    def check_scan(self, file, doc_kind: str, expected: dict) -> ScanCheckResult:
        raise NotConnected("ШІ-перевірку сканів ще не підключено: чекаємо відповіді юриста.")


BACKENDS = {
    "stub": "integrations.scan_ai.StubScanCheck",
    "external": "integrations.scan_ai.ExternalScanCheck",
}


def get_scan_checker() -> ScanChecker:
    return get_backend("scan_ai", BACKENDS)
