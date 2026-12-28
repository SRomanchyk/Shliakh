"""Електронний документообіг: договір-заявка, рахунок, акт і е-ТТН через оператора ЕДО.

Налаштування: ``INTEGRATION_EDO_BACKEND`` = ``stub`` (за замовчуванням) | ``vchasno`` | ``medoc``.

Сьогодні документи формуються на платформі (дані ТТН зберігаються в рейсі, PDF — у себе)
і нікуди не надсилаються. Заглушка так і поводиться: «надіслати» = нічого не робити.
Продукт поки її не викликає; точка підключення — після підписання договору-заявки
й після завантаження (е-ТТН).
"""

from dataclasses import dataclass

from .base import NotConnected, get_backend, require_setting


@dataclass(frozen=True)
class EdoDocument:
    kind: str                   # "contract", "invoice", "act", "ttn"
    number: str
    data: dict                  # реквізити документа (напр. Trip.ttn_data)
    pdf: bytes | None = None


@dataclass(frozen=True)
class EdoResult:
    status: str                 # "local" (заглушка), "sent", "signed", "rejected"
    provider: str
    reference: str = ""         # номер документа в системі оператора


class EdoProvider:
    """Інтерфейс оператора ЕДО / е-ТТН."""

    name = "base"

    def send(self, document: EdoDocument, sender_code: str, recipient_code: str) -> EdoResult:  # pragma: no cover
        raise NotImplementedError

    def status(self, reference: str) -> EdoResult:  # pragma: no cover
        raise NotImplementedError


class StubEdo(EdoProvider):
    """Документ лишається на платформі; зовнішнього обміну немає."""

    name = "stub"

    def send(self, document: EdoDocument, sender_code: str, recipient_code: str) -> EdoResult:
        return EdoResult(status="local", provider=self.name)

    def status(self, reference: str) -> EdoResult:
        return EdoResult(status="local", provider=self.name, reference=reference)


class _OperatorEdo(EdoProvider):
    service = ""
    key_setting = ""

    def __init__(self):
        self.token = require_setting(self.key_setting, self.service)

    def send(self, document, sender_code, recipient_code):
        raise NotConnected(f"{self.service} ще не підключено: потрібен договір з оператором.")

    def status(self, reference):
        raise NotConnected(f"{self.service} ще не підключено.")


class VchasnoEdo(_OperatorEdo):
    """Місце для Вчасно ЕДО / Вчасно.ТТН. Знадобиться ``VCHASNO_API_TOKEN``."""

    name, service, key_setting = "vchasno", "Вчасно", "VCHASNO_API_TOKEN"


class MedocEdo(_OperatorEdo):
    """Місце для M.E.Doc ТТН (відкрита Swagger-документація). Знадобиться ``MEDOC_API_TOKEN``."""

    name, service, key_setting = "medoc", "M.E.Doc", "MEDOC_API_TOKEN"


BACKENDS = {
    "stub": "integrations.edo.StubEdo",
    "vchasno": "integrations.edo.VchasnoEdo",
    "medoc": "integrations.edo.MedocEdo",
}


def get_edo() -> EdoProvider:
    return get_backend("edo", BACKENDS)
