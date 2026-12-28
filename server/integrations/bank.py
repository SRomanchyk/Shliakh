"""Банк: резерв оплати рейсу (холд або ескроу) і, згодом, виплата перевізнику.

Налаштування: ``INTEGRATION_BANK_BACKEND`` = ``stub`` (за замовчуванням) | ``bank``.

Сьогодні резерв — кнопка-імітація: платформа лише записує суму. Заглушка погоджує будь-який
резерв, як і продукт зараз. Виплати перевізнику Сергій відклав (рішення 28.12.2026), тож
методи ``release`` і ``refund`` — лише орієнтир для майбутнього; продукт їх не викликає.
"""

from dataclasses import dataclass
from decimal import Decimal

from .base import NotConnected, get_backend, require_setting


@dataclass(frozen=True)
class ReserveResult:
    reference: str              # номер холду / операції в банку ("" для заглушки)
    provider: str


class PaymentGateway:
    """Інтерфейс банку для резерву коштів рейсу."""

    name = "base"

    def reserve(self, trip_ref: str, amount: Decimal, payer=None) -> ReserveResult:  # pragma: no cover
        """Зарезервувати ``amount`` грн замовника під рейс ``trip_ref`` (номер ТТН)."""
        raise NotImplementedError

    def release(self, reference: str, amount: Decimal) -> None:  # pragma: no cover
        """Перерахувати кошти перевізнику (відкладено)."""
        raise NotImplementedError

    def refund(self, reference: str) -> None:  # pragma: no cover
        """Повернути резерв замовнику (скасування рейсу)."""
        raise NotImplementedError


class StubGateway(PaymentGateway):
    """Імітація банку: резерв завжди успішний, гроші нікуди не рухаються."""

    name = "stub"

    def reserve(self, trip_ref: str, amount: Decimal, payer=None) -> ReserveResult:
        return ReserveResult(reference="", provider=self.name)

    def release(self, reference: str, amount: Decimal) -> None:
        return None

    def refund(self, reference: str) -> None:
        return None


class BankGateway(PaymentGateway):
    """Місце для справжнього банку (ескроу-рахунок або холд через еквайринг).

    Банк ще не обрано. Знадобиться: ``BANK_API_URL``, ``BANK_API_TOKEN`` (у .env),
    HTTP-клієнт і перевірка підпису сповіщень банку (вебхуків).
    """

    name = "bank"

    def __init__(self):
        self.api_url = require_setting("BANK_API_URL", "Банк")
        self.token = require_setting("BANK_API_TOKEN", "Банк")

    def reserve(self, trip_ref: str, amount: Decimal, payer=None) -> ReserveResult:
        raise NotConnected("Банк ще не підключено: резерв можливий лише в режимі імітації.")

    def release(self, reference: str, amount: Decimal) -> None:
        raise NotConnected("Банк ще не підключено.")

    def refund(self, reference: str) -> None:
        raise NotConnected("Банк ще не підключено.")


BACKENDS = {
    "stub": "integrations.bank.StubGateway",
    "bank": "integrations.bank.BankGateway",
}


def get_gateway() -> PaymentGateway:
    return get_backend("bank", BACKENDS)
