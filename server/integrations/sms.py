"""SMS: коди входу для водія та короткі сповіщення.

Налаштування: ``INTEGRATION_SMS_BACKEND`` = ``stub`` (за замовчуванням) | ``turbosms``.

Продукт викликає SMS для входу водія за кодом (fleet/login.py). Доки TurboSMS не підключено, працює
заглушка: нічого не відправляє, а в режимі розробки пише текст у журнал сервера (див. StubSms).
"""

import logging
from collections import deque
from dataclasses import dataclass

from django.conf import settings

from .base import NotConnected, get_backend, require_setting

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SmsResult:
    sent: bool
    provider: str
    reference: str = ""
    message: str = ""


class SmsGateway:
    """Інтерфейс SMS-шлюзу."""

    name = "base"
    # Чи справді доходить SMS до людини. Заглушка — ні: тоді вхід водія за кодом вимкнено (fleet/login.py),
    # і сторінка /driver радить попросити посилання в диспетчера.
    delivers = True

    def send(self, phone: str, text: str) -> SmsResult:  # pragma: no cover - інтерфейс
        raise NotImplementedError


class StubSms(SmsGateway):
    """Нічого не надсилає. У режимі розробки (DEBUG) пише текст SMS у журнал сервера (консоль), щоб код входу
    водія можна було перевірити вручну; на робочому сервері (DEBUG вимкнено) текст нікуди не пишеться.
    Останні повідомлення лишаються в пам'яті (``outbox``) — для тестів."""

    name = "stub"
    delivers = False
    outbox: deque = deque(maxlen=20)

    def send(self, phone: str, text: str) -> SmsResult:
        StubSms.outbox.append((phone, text))
        if settings.DEBUG:
            log.warning("SMS (заглушка, не надіслано) на %s: %s", phone, text)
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
