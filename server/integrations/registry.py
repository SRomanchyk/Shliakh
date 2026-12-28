"""Державні реєстри: пошук компанії за кодом ЄДРПОУ / РНОКПП, санкції, суди.

Налаштування: ``INTEGRATION_REGISTRY_BACKEND`` = ``stub`` (за замовчуванням) | ``youscore``
| ``opendatabot``.

Сьогодні реквізити компанія вводить вручну. Заглушка не вигадує даних: на будь-який код
відповідає «не підключено», а кабінет просить заповнити поля самостійно.
"""

import re
from dataclasses import dataclass, field

from .base import IntegrationError, NotConnected, get_backend, require_setting

FOUND, NOT_FOUND, NOT_CONNECTED = "found", "not_found", "not_connected"


@dataclass(frozen=True)
class CompanyInfo:
    """Відомості з реєстру (лише те, що повернув справжній сервіс)."""

    code: str
    name: str = ""
    short_name: str = ""
    address: str = ""
    director: str = ""
    state: str = ""             # «зареєстровано», «припинено»…
    kved: str = ""
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class LookupResult:
    status: str                 # FOUND | NOT_FOUND | NOT_CONNECTED
    provider: str
    company: CompanyInfo | None = None
    message: str = ""


@dataclass(frozen=True)
class RiskResult:
    status: str                 # NOT_CONNECTED або "checked"
    provider: str
    sanctions: bool | None = None   # None — не перевірено
    court_cases: int | None = None
    message: str = ""


def check_code(code: str) -> str:
    code = (code or "").strip()
    if not re.fullmatch(r"\d{8}|\d{10}", code):
        raise IntegrationError("Код має містити 8 цифр (ЄДРПОУ) або 10 цифр (РНОКПП для ФОП).")
    return code


class CompanyRegistry:
    """Інтерфейс реєстру компаній."""

    name = "base"

    def lookup(self, code: str) -> LookupResult:  # pragma: no cover - інтерфейс
        """Знайти компанію за кодом для автозаповнення реєстрації."""
        raise NotImplementedError

    def check_risks(self, code: str) -> RiskResult:  # pragma: no cover - інтерфейс
        """Перевірити контрагента: санкції РНБО, суди, стан у ЄДР."""
        raise NotImplementedError


class StubRegistry(CompanyRegistry):
    """Реєстр не підключено: жодних вигаданих даних, лише чесна відповідь."""

    name = "stub"
    MESSAGE = "Перевірку в ЄДР ще не підключено. Заповніть реквізити вручну."

    def lookup(self, code: str) -> LookupResult:
        check_code(code)
        return LookupResult(status=NOT_CONNECTED, provider=self.name, message=self.MESSAGE)

    def check_risks(self, code: str) -> RiskResult:
        check_code(code)
        return RiskResult(status=NOT_CONNECTED, provider=self.name,
                          message="Перевірку санкцій і судів ще не підключено.")


class _ApiRegistry(CompanyRegistry):
    """Спільне для комерційних API (YouScore, Opendatabot): ключ у .env, HTTP-запит, розбір JSON."""

    service = ""
    key_setting = ""

    def __init__(self):
        self.api_key = require_setting(self.key_setting, self.service)

    def lookup(self, code: str) -> LookupResult:
        check_code(code)
        raise NotConnected(f"{self.service}: справжній запит ще не реалізовано (потрібен договір).")

    def check_risks(self, code: str) -> RiskResult:
        check_code(code)
        raise NotConnected(f"{self.service}: справжній запит ще не реалізовано (потрібен договір).")


class YouScoreRegistry(_ApiRegistry):
    """Місце для YouScore API (YouControl). Знадобиться ``YOUSCORE_API_KEY``."""

    name, service, key_setting = "youscore", "YouScore", "YOUSCORE_API_KEY"


class OpendatabotRegistry(_ApiRegistry):
    """Місце для Opendatabot API. Знадобиться ``OPENDATABOT_API_KEY``."""

    name, service, key_setting = "opendatabot", "Opendatabot", "OPENDATABOT_API_KEY"


BACKENDS = {
    "stub": "integrations.registry.StubRegistry",
    "youscore": "integrations.registry.YouScoreRegistry",
    "opendatabot": "integrations.registry.OpendatabotRegistry",
}


def get_registry() -> CompanyRegistry:
    return get_backend("registry", BACKENDS)


def lookup_company(code: str) -> LookupResult:
    """Зручна точка для кабінету / реєстрації: знайти компанію за кодом.

    Будь-яка відмова сервісу перетворюється на «не підключено» з поясненням, щоб реєстрація
    ніколи не зупинялася через зовнішній сервіс — людина завжди може ввести дані вручну.
    """
    code = check_code(code)
    try:
        return get_registry().lookup(code)
    except NotConnected as exc:
        return LookupResult(status=NOT_CONNECTED, provider="none", message=str(exc))
