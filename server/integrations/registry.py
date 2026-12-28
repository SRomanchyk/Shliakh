"""Державні реєстри: пошук компанії за кодом ЄДРПОУ / РНОКПП, санкції, ризики.

Налаштування: ``INTEGRATION_REGISTRY_BACKEND`` = ``stub`` (за замовчуванням) | ``youscore``
| ``opendatabot``.

Заглушка не вигадує даних: на будь-який код відповідає «не підключено», а кабінет просить
заповнити поля самостійно. Справжня реалізація — ``YouScoreRegistry`` (потрібен ``YOUSCORE_API_KEY``).
"""

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from django.core.cache import cache

from .base import IntegrationError, NotConnected, get_backend, require_setting, setting

FOUND, NOT_FOUND, NOT_CONNECTED = "found", "not_found", "not_connected"
PENDING = "pending"     # реєстр оновлює дані — спробувати трохи згодом
ERROR = "error"         # сервіс підключено, але він зараз не відповів як слід
CHECKED = "checked"     # перевірку ризиків виконано

# Стан компанії в ЄДР, зведений до трьох значень (для кабінету й адмінки)
STATE_REGISTERED, STATE_TERMINATING, STATE_TERMINATED = "registered", "terminating", "terminated"
STATE_LABELS = {
    STATE_REGISTERED: "зареєстровано",
    STATE_TERMINATING: "в процесі припинення",
    STATE_TERMINATED: "припинено",
}


@dataclass(frozen=True)
class CompanyInfo:
    """Відомості з реєстру (лише те, що повернув справжній сервіс; порожнє — не повернув)."""

    code: str
    name: str = ""              # назва без форми власності (для поля «Назва»); для ФОП — ПІБ
    short_name: str = ""        # скорочене найменування з реєстру, напр. ТОВ "АГРО-СХІД"
    full_name: str = ""         # повне найменування
    legal_form: str = ""        # організаційно-правова форма як у реєстрі
    legal_form_code: str = ""   # та сама форма з нашого списку (ТОВ, ФОП, ПП…); "" — не розпізнали
    address: str = ""
    director: str = ""
    state: str = ""             # стан як написав реєстр
    state_code: str = ""        # STATE_REGISTERED | STATE_TERMINATING | STATE_TERMINATED | ""
    kved: str = ""              # код основного КВЕД, напр. 01.11
    kved_name: str = ""
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class LookupResult:
    status: str                 # FOUND | NOT_FOUND | NOT_CONNECTED | PENDING | ERROR
    provider: str
    company: CompanyInfo | None = None
    message: str = ""


@dataclass(frozen=True)
class RiskResult:
    status: str                 # NOT_CONNECTED | CHECKED | PENDING | NOT_FOUND
    provider: str
    sanctions: bool | None = None   # None — не перевірено
    court_cases: int | None = None
    message: str = ""
    factors: tuple = ()         # помітні ризики: ({"group", "name", "value", "level"}, …)
    url: str = ""               # сторінка з подробицями в сервісі, якщо він її дав


def check_code(code: str) -> str:
    code = (code or "").strip()
    if not re.fullmatch(r"\d{8}|\d{10}", code):
        raise IntegrationError("Код має містити 8 цифр (ЄДРПОУ) або 10 цифр (РНОКПП для ФОП).")
    return code


# Повна назва організаційно-правової форми → коротка з нашого списку (Company.LegalForm).
# Довші назви стоять раніше, бо «ПРИВАТНЕ АКЦІОНЕРНЕ ТОВАРИСТВО» містить «АКЦІОНЕРНЕ ТОВАРИСТВО».
LEGAL_FORMS = [
    ("СІЛЬСЬКОГОСПОДАРСЬКЕ ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ", "СТОВ"),
    ("ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ", "ТОВ"),
    ("ПРИВАТНЕ СІЛЬСЬКОГОСПОДАРСЬКЕ ПІДПРИЄМСТВО", "ПСП"),
    ("ПРИВАТНЕ АКЦІОНЕРНЕ ТОВАРИСТВО", "ПрАТ"),
    ("ПУБЛІЧНЕ АКЦІОНЕРНЕ ТОВАРИСТВО", "АТ"),
    ("АКЦІОНЕРНЕ ТОВАРИСТВО", "АТ"),
    ("ПРИВАТНЕ ПІДПРИЄМСТВО", "ПП"),
    ("ФЕРМЕРСЬКЕ ГОСПОДАРСТВО", "ФГ"),
    ("ФІЗИЧНА ОСОБА-ПІДПРИЄМЕЦЬ", "ФОП"),
    ("ФІЗИЧНА ОСОБА - ПІДПРИЄМЕЦЬ", "ФОП"),
]
SHORT_FORMS = sorted({short for _, short in LEGAL_FORMS} | {"ФОП"}, key=len, reverse=True)


def legal_form_code(legal_form: str) -> str:
    """«ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ» → «ТОВ». Невідома форма → «Інше», порожня → ""."""
    text = " ".join((legal_form or "").upper().replace("’", "'").split())
    if not text:
        return ""
    for full, short in LEGAL_FORMS:
        if text == full or text.startswith(full):
            return short
    if text in {s.upper() for s in SHORT_FORMS}:
        return next(s for s in SHORT_FORMS if s.upper() == text)
    return "Інше"


def strip_quotes(text: str) -> str:
    """'"Ю-КОНТРОЛ"' або «Агро» → без лапок по краях."""
    return (text or "").strip().strip("\"'«»“”„ ").strip()


def name_without_form(short_name: str) -> str:
    """ТОВ "АГРО-СХІД" → АГРО-СХІД (запасний шлях, якщо реєстр не дав окремої назви)."""
    text = (short_name or "").strip()
    for form in SHORT_FORMS:
        if text.upper().startswith(form.upper() + " "):
            text = text[len(form):]
            break
    return strip_quotes(text)


def state_code(state: str) -> str:
    """Текст стану з ЄДР → STATE_*. Невідомий текст → "" (показуємо як є)."""
    text = (state or "").lower()
    if not text:
        return ""
    if "не перебуває в процесі припинення" in text or text.strip() == "зареєстровано":
        return STATE_REGISTERED
    if "в процесі припинення" in text or "банкрут" in text:
        return STATE_TERMINATING
    if "припинен" in text:
        return STATE_TERMINATED
    if "зареєстр" in text:
        return STATE_REGISTERED
    return ""


class CompanyRegistry:
    """Інтерфейс реєстру компаній."""

    name = "base"

    def lookup(self, code: str) -> LookupResult:  # pragma: no cover - інтерфейс
        """Знайти компанію за кодом для автозаповнення реєстрації."""
        raise NotImplementedError

    def check_risks(self, code: str) -> RiskResult:  # pragma: no cover - інтерфейс
        """Перевірити контрагента: санкції, ризики, стан у ЄДР."""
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
    """YouScore API (YouControl).

    Документація: https://api.youscore.com.ua/swagger/index.html (специфікація OpenAPI —
    https://api.youscore.com.ua/swagger/v1/swagger.json), опис кінцевих точок —
    https://youscore.com.ua/en/faq/detailed-information-on-endpoints/.

    Що взято з документації:
      * ``GET /v1/usr/{contractorCode}`` — реєстраційні дані (ЄДР); код ЄДРПОУ або РНОКПП ФОП;
        відповіді 200, 202 «Update in progress», 400, 404, 451; при перевищенні частоти — 429.
      * ``GET /v1/expressAnalysis/{contractorCode}`` — експрес-аналіз ризиків: список ``features``
        з ``featureId``, ``featureName``, ``group``, ``caution`` (min / average / max), ``value``,
        ``valueCode``; санкції — ``featureId`` 25.
      * ключ — у заголовку ``Authorization: bearer <ключ>`` (або параметром ``apiKey``; ми
        беремо заголовок, щоб ключ не потрапляв у журнали адрес).

    ПЕРЕВІРИТИ НА ТЕСТОВОМУ КЛЮЧІ (позначено «TODO(тестовий ключ)» нижче): адресу сервера
    (у специфікації немає блоку servers — беремо домен документації), формат відповіді для ФОП,
    тип поля ``address`` (у схемі без типу), поля ``mainEconomicActivity`` (схему не бачили,
    лише приклад code/description), чи справді ``valueCode`` 0 означає «ризику немає».
    """

    name, service, key_setting = "youscore", "YouScore", "YOUSCORE_API_KEY"
    DEFAULT_URL = "https://api.youscore.com.ua"  # TODO(тестовий ключ): підтвердити адресу
    SANCTIONS_FEATURE = 25

    def __init__(self):
        super().__init__()
        self.base_url = str(setting("YOUSCORE_API_URL", self.DEFAULT_URL)).rstrip("/")
        try:
            self.timeout = float(setting("YOUSCORE_TIMEOUT", 10))
        except (TypeError, ValueError):
            self.timeout = 10.0

    # --- HTTP -------------------------------------------------------------------------------

    def _get(self, path: str, code: str) -> tuple[int, object]:
        """GET до YouScore. Повертає (код відповіді, JSON або None). Помилки → IntegrationError."""
        url = f"{self.base_url}{path}{urllib.parse.quote(code)}"
        request = urllib.request.Request(url, headers={
            "Accept": "application/json",
            "Authorization": f"bearer {self.api_key}",
        })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310 — адреса з налаштувань
                status, body = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, body = exc.code, b""
            if status == 404:
                return status, None
            raise self._http_error(status) from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise IntegrationError("YouScore не відповідає. Спробуйте пізніше або заповніть вручну.") from exc
        if status == 204 or not body:
            return status, None
        try:
            return status, json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise IntegrationError("YouScore повернув незрозумілу відповідь.") from exc

    @staticmethod
    def _http_error(status: int) -> IntegrationError:
        if status in (401, 403):
            return NotConnected("YouScore: ключ YOUSCORE_API_KEY недійсний або не має доступу.")
        if status == 402:
            return IntegrationError("YouScore: вичерпано оплачені запити.")
        if status == 429:
            return IntegrationError("YouScore: забагато запитів за хвилину. Спробуйте трохи згодом.")
        if status == 451:
            return IntegrationError("YouScore: дані про цю особу недоступні з юридичних причин.")
        if status == 400:
            return IntegrationError("YouScore не прийняв код. Перевірте його.")
        return IntegrationError(f"YouScore тимчасово недоступний (помилка {status}).")

    # --- ЄДР --------------------------------------------------------------------------------

    def lookup(self, code: str) -> LookupResult:
        code = check_code(code)
        status, data = self._get("/v1/usr/", code)
        if status == 404:
            return LookupResult(status=NOT_FOUND, provider=self.name,
                                message="У ЄДР немає компанії з таким кодом. Перевірте код.")
        if status == 202 or not isinstance(data, dict):
            return LookupResult(status=PENDING, provider=self.name,
                                message="Реєстр саме оновлює дані про цю компанію. Спробуйте за хвилину.")
        return LookupResult(status=FOUND, provider=self.name, company=self.parse_usr(code, data))

    @classmethod
    def parse_usr(cls, code: str, data: dict) -> CompanyInfo:
        """Відповідь ``/v1/usr/{code}`` → CompanyInfo. Беремо лише поля, описані в документації."""
        names = data.get("name") if isinstance(data.get("name"), dict) else {}
        full_name = _text(names.get("fullName"))
        short_name = _text(names.get("shortName"))
        legal_form = _text(data.get("legalForm"))
        contractor_type = _text(data.get("contractorType")).upper()
        is_fop = "ФОП" in contractor_type or "ПІДПРИЄМЕЦЬ" in contractor_type or len(code) == 10
        form = "ФОП" if is_fop else legal_form_code(legal_form)
        # TODO(тестовий ключ): для ФОП схему відповіді не бачили; ПІБ шукаємо в тих самих полях.
        name = strip_quotes(_text(data.get("legalPersonName"))) or name_without_form(short_name or full_name)

        state = _text(data.get("status"))
        termination = data.get("terminationStatus")
        if not state and isinstance(termination, dict):
            state = _text(termination.get("status"))

        main = data.get("mainEconomicActivity") if isinstance(data.get("mainEconomicActivity"), dict) else None
        if main is None:
            main = next((a for a in data.get("economicActivities") or []
                         if isinstance(a, dict) and a.get("isMain")), None) or {}

        return CompanyInfo(
            code=code,
            name=name,
            short_name=short_name,
            full_name=full_name,
            legal_form=legal_form or ("ФІЗИЧНА ОСОБА-ПІДПРИЄМЕЦЬ" if is_fop else ""),
            legal_form_code=form,
            address=cls._address(data),
            director=cls._director(data.get("signers")),
            state=state,
            state_code=state_code(state),
            kved=_text(main.get("code")),
            kved_name=_text(main.get("description")),
            extra={"contractor_type": _text(data.get("contractorType")),
                   "actual_date": _text(data.get("actualDate"))},
        )

    @staticmethod
    def _address(data: dict) -> str:
        """``address`` — рядок у прикладі документації, але в схемі без типу; підстраховуємось
        складанням з ``addressParts``. TODO(тестовий ключ): перевірити справжній тип."""
        address = data.get("address")
        if isinstance(address, str) and address.strip():
            return address.strip()
        if isinstance(address, dict):
            for key in ("address", "fullAddress", "value"):
                if _text(address.get(key)):
                    return _text(address.get(key))
        parts = data.get("addressParts") if isinstance(data.get("addressParts"), dict) else {}
        street = " ".join(p for p in (_text(parts.get("streetType")), _text(parts.get("street"))) if p)
        building = f"буд. {_text(parts.get('building'))}" if _text(parts.get("building")) else ""
        apartment = " ".join(p for p in (_text(parts.get("apartmentType")), _text(parts.get("apartment"))) if p)
        pieces = [_text(parts.get("zip")), _text(parts.get("region")), _text(parts.get("district")),
                  _text(parts.get("city")), street, building, apartment]
        return ", ".join(p for p in pieces if p)

    @staticmethod
    def _director(signers) -> str:
        """Керівник — підписант з роллю «керівник» (так у прикладі документації)."""
        people = [s for s in signers or [] if isinstance(s, dict) and _text(s.get("name"))]
        head = next((s for s in people if "керівник" in _text(s.get("role")).lower()), None)
        return _text(head.get("name")) if head else ""

    # --- Ризики -----------------------------------------------------------------------------

    def check_risks(self, code: str) -> RiskResult:
        code = check_code(code)
        status, data = self._get("/v1/expressAnalysis/", code)
        if status == 404:
            return RiskResult(status=NOT_FOUND, provider=self.name, message="Компанію з таким кодом не знайдено.")
        if status == 202 or not isinstance(data, dict):
            return RiskResult(status=PENDING, provider=self.name,
                              message="Сервіс саме оновлює дані. Спробуйте за хвилину.")
        return self.parse_express(data)

    @classmethod
    def parse_express(cls, data: dict) -> RiskResult:
        features = [f for f in data.get("features") or [] if isinstance(f, dict)]
        sanctions = None
        factors = []
        for f in features:
            caution = _text(f.get("caution")).lower()
            if f.get("featureId") == cls.SANCTIONS_FEATURE:
                # TODO(тестовий ключ): valueCode 0 / caution min вважаємо «санкцій немає».
                value_code = f.get("valueCode")
                sanctions = value_code != 0 if isinstance(value_code, int) else caution in ("max", "average")
            if caution in ("max", "average"):
                factors.append({
                    "group": _text(f.get("group")),
                    "name": _text(f.get("featureName")),
                    "value": _text(f.get("value")),
                    "level": "високий" if caution == "max" else "середній",
                })
        factors.sort(key=lambda x: x["level"] != "високий")
        if sanctions:
            message = "Є санкції, пов'язані з компанією."
        elif factors:
            message = f"Помітних ризиків: {len(factors)}."
        else:
            message = "Помітних ризиків не знайдено."
        return RiskResult(status=CHECKED, provider=cls.name, sanctions=sanctions, message=message,
                          factors=tuple(factors), url=_safe_url(data.get("url")))


class OpendatabotRegistry(_ApiRegistry):
    """Місце для Opendatabot API. Знадобиться ``OPENDATABOT_API_KEY``."""

    name, service, key_setting = "opendatabot", "Opendatabot", "OPENDATABOT_API_KEY"


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _safe_url(value) -> str:
    """Посилання з відповіді сервісу показуємо лише якщо воно https:// (не javascript: тощо)."""
    url = _text(value)
    return url if url.lower().startswith("https://") else ""


BACKENDS = {
    "stub": "integrations.registry.StubRegistry",
    "youscore": "integrations.registry.YouScoreRegistry",
    "opendatabot": "integrations.registry.OpendatabotRegistry",
}

# Знайдене зберігаємо на добу: кожен запит до платного сервісу коштує грошей, а реквізити рідко змінюються.
CACHE_SECONDS = 24 * 60 * 60


def get_registry() -> CompanyRegistry:
    return get_backend("registry", BACKENDS)


def lookup_company(code: str) -> LookupResult:
    """Зручна точка для кабінету / реєстрації: знайти компанію за кодом.

    Відмова сервісу не зупиняє реєстрацію: «не підключено» (NOT_CONNECTED) або «не відповів»
    (ERROR) з поясненням — людина завжди може ввести дані вручну. Неправильний код —
    IntegrationError (перевіряється до звернення до сервісу).
    """
    code = check_code(code)
    try:
        registry = get_registry()
    except NotConnected as exc:
        return LookupResult(status=NOT_CONNECTED, provider="none", message=str(exc))
    key = f"shliakh:registry:{registry.name}:{code}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        result = registry.lookup(code)
    except NotConnected as exc:
        return LookupResult(status=NOT_CONNECTED, provider=registry.name, message=str(exc))
    except IntegrationError as exc:
        return LookupResult(status=ERROR, provider=registry.name, message=str(exc))
    if result.status in (FOUND, NOT_FOUND):
        cache.set(key, result, CACHE_SECONDS)
    return result


def check_company_risks(code: str) -> RiskResult:
    """Перевірка контрагента для оператора. Без кешу: оператор хоче свіжі дані."""
    code = check_code(code)
    try:
        return get_registry().check_risks(code)
    except NotConnected as exc:
        return RiskResult(status=NOT_CONNECTED, provider="none", message=str(exc))
    except IntegrationError as exc:
        return RiskResult(status=ERROR, provider="none", message=str(exc))
