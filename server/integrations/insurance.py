"""Страхування вантажу й відповідальності перевізника.

Налаштування: ``INTEGRATION_INSURANCE_BACKEND`` = ``stub`` (за замовчуванням) | ``insurer``.

Сьогодні страхування на платформі немає (у структурі — поле «застраховано»). Публічних API
українських страховиків для вантажу не знайдено (див. ``docs/integrations.md``); реалістичний
шлях — генеральний договір і передача реєстру рейсів (бордеро). Заглушка відповідає
«не застраховано через платформу». Продукт її поки не викликає.
"""

from dataclasses import dataclass
from decimal import Decimal

from .base import NotConnected, get_backend, require_setting


@dataclass(frozen=True)
class PolicyResult:
    insured: bool
    provider: str
    policy_number: str = ""
    premium: Decimal | None = None
    message: str = ""


class InsuranceProvider:
    """Інтерфейс страховика."""

    name = "base"

    def insure_trip(self, trip_ref: str, cargo: str, value: Decimal) -> PolicyResult:  # pragma: no cover
        """Застрахувати вантаж рейсу (або додати рейс у реєстр генерального договору)."""
        raise NotImplementedError


class StubInsurance(InsuranceProvider):
    name = "stub"

    def insure_trip(self, trip_ref: str, cargo: str, value: Decimal) -> PolicyResult:
        return PolicyResult(insured=False, provider=self.name,
                            message="Страхування через платформу ще не підключено.")


class InsurerApi(InsuranceProvider):
    """Місце для страховика (обміну за генеральним договором). Знадобиться ``INSURANCE_API_TOKEN``."""

    name = "insurer"

    def __init__(self):
        self.token = require_setting("INSURANCE_API_TOKEN", "Страхова")

    def insure_trip(self, trip_ref: str, cargo: str, value: Decimal) -> PolicyResult:
        raise NotConnected("Страхову компанію ще не підключено: потрібен генеральний договір.")


BACKENDS = {
    "stub": "integrations.insurance.StubInsurance",
    "insurer": "integrations.insurance.InsurerApi",
}


def get_insurance() -> InsuranceProvider:
    return get_backend("insurance", BACKENDS)
