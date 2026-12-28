"""SMS: коди входу для водія та короткі сповіщення.

Налаштування: ``INTEGRATION_SMS_BACKEND`` = ``stub`` (за замовчуванням) | ``turbosms``.

Сьогодні SMS не надсилаються (водій відкриває рейс за посиланням). Заглушка нічого не
відправляє й не друкує текст повідомлення (у ньому може бути код входу) — лише повертає
«не надіслано». Продукт її поки не викликає.
"""

from dataclasses import dataclass

from .base import NotConnected, get_backend, require_setting


@dataclass(frozen=True)
class SmsResult:
    sent: bool
    provider: str
    reference: str = ""
    message: str = ""


class SmsGateway:
    """Інтерфейс SMS-шлюзу."""

    name = "base"

    def send(self, phone: str, text: str) -> SmsResult:  # pragma: no cover - інтерфейс
        raise NotImplementedError


class StubSms(SmsGateway):
    name = "stub"

    def send(self, phone: str, text: str) -> SmsResult:
        return SmsResult(sent=False, provider=self.name, message="SMS-шлюз ще не підключено.")


class TurboSms(SmsGateway):
    """Місце для TurboSMS (HTTP API, JSON). Знадобиться ``TURBOSMS_API_TOKEN`` і
    ``SMS_SENDER_NAME`` (зареєстроване альфа-ім'я)."""

    name = "turbosms"

    def __init__(self):
        self.token = require_setting("TURBOSMS_API_TOKEN", "TurboSMS")
        self.sender = require_setting("SMS_SENDER_NAME", "TurboSMS")

    def send(self, phone: str, text: str) -> SmsResult:
        raise NotConnected("TurboSMS ще не підключено.")


BACKENDS = {
    "stub": "integrations.sms.StubSms",
    "turbosms": "integrations.sms.TurboSms",
}


def get_sms() -> SmsGateway:
    return get_backend("sms", BACKENDS)
