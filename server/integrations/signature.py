"""Підпис документів КЕП (е-ТТН, договір-заявка, акт).

Налаштування: ``INTEGRATION_SIGNATURE_BACKEND`` = ``stub`` (за замовчуванням) | ``diia`` | ``idgov``.

Сьогодні підпис — кнопка-імітація: платформа фіксує час підпису стороною. Заглушка робить
саме це. Справжній підпис — через Дія.Підпис (договір із Порталом Дія) або віджет
ID.GOV.UA; див. ``docs/integrations.md``, розділ «КЕП».
"""

from dataclasses import dataclass, field
from datetime import datetime

from django.utils import timezone

from .base import NotConnected, get_backend, require_setting


@dataclass(frozen=True)
class SignatureRequest:
    """Що підписуємо: вид документа, його номер, сторона й хто натиснув «Підписати»."""

    document_kind: str          # "ttn", "contract", "act"
    document_id: str            # номер документа на платформі (напр. номер ТТН)
    side: str                   # "shipper", "driver", "consignee", "carrier", "customer"
    signer: object = None       # користувач платформи (може бути None, напр. водій за посиланням)
    payload: dict = field(default_factory=dict)  # дані документа (для справжнього підпису)


@dataclass(frozen=True)
class SignatureResult:
    signed_at: datetime
    provider: str               # хто підписав технічно: "stub", "diia"…
    reference: str = ""         # номер підпису / документа в зовнішньому сервісі


class DocumentSigner:
    """Інтерфейс підпису документів."""

    name = "base"

    def sign(self, request: SignatureRequest) -> SignatureResult:  # pragma: no cover - інтерфейс
        raise NotImplementedError

    def verify(self, reference: str) -> bool:  # pragma: no cover - інтерфейс
        """Чи дійсний підпис за номером у зовнішньому сервісі."""
        raise NotImplementedError


class StubSigner(DocumentSigner):
    """Імітація: підпис = позначка часу, як у продукті сьогодні. Жодних зовнішніх запитів."""

    name = "stub"

    def sign(self, request: SignatureRequest) -> SignatureResult:
        return SignatureResult(signed_at=timezone.now(), provider=self.name)

    def verify(self, reference: str) -> bool:
        return True


class DiiaSigner(DocumentSigner):
    """Місце для Дія.Підпису (Портал Дія; технічну документацію видають після договору).

    Знадобиться: ``DIIA_API_URL``, ``DIIA_ACQUIRER_TOKEN`` (у .env), HTTP-клієнт
    (стандартний urllib або пакет requests — за погодженням), підписання у форматі PAdES/CAdES.
    """

    name = "diia"

    def __init__(self):
        self.api_url = require_setting("DIIA_API_URL", "Дія.Підпис")
        self.token = require_setting("DIIA_ACQUIRER_TOKEN", "Дія.Підпис")

    def sign(self, request: SignatureRequest) -> SignatureResult:
        raise NotConnected("Дія.Підпис ще не підключено: потрібен договір із Порталом Дія.")

    def verify(self, reference: str) -> bool:
        raise NotConnected("Дія.Підпис ще не підключено.")


class IdGovSigner(DocumentSigner):
    """Місце для віджета підпису ID.GOV.UA (будь-який КЕП: файловий, токен, хмарний, Дія.Підпис).

    Знадобиться: ``IDGOV_CLIENT_ID``, ``IDGOV_CLIENT_SECRET`` (у .env) і сертифікат
    технологічної печатки платформи (файл поза Git).
    """

    name = "idgov"

    def __init__(self):
        self.client_id = require_setting("IDGOV_CLIENT_ID", "ID.GOV.UA")
        self.client_secret = require_setting("IDGOV_CLIENT_SECRET", "ID.GOV.UA")

    def sign(self, request: SignatureRequest) -> SignatureResult:
        raise NotConnected("Підпис через ID.GOV.UA ще не підключено: потрібен договір.")

    def verify(self, reference: str) -> bool:
        raise NotConnected("Перевірку підпису через ID.GOV.UA ще не підключено.")


BACKENDS = {
    "stub": "integrations.signature.StubSigner",
    "diia": "integrations.signature.DiiaSigner",
    "idgov": "integrations.signature.IdGovSigner",
}


def get_signer() -> DocumentSigner:
    return get_backend("signature", BACKENDS)
