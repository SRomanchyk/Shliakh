"""П-5. Вхід водія за номером телефону й кодом з SMS.

1. Водій вводить номер на /driver. Якщо номер є в картці одного працюючого водія, йому приходить SMS
   з кодом із 6 цифр (діє 10 хв, до 5 спроб). Для невідомого номера SMS не надсилаємо, але відповідь
   та сама — за нею не з'ясувати, чи є людина водієм.
2. Водій вводить код — отримує особисте посилання /d/<токен> (fleet.DriverAccess, спосіб «sms», діє
   30 днів від останнього відвідування). Далі все працює, як із посиланням від диспетчера.

Один номер — один водій. Якщо номер записано в кількох працюючих водіїв (у різних перевізників або
двічі в одного), вхід за кодом неможливий: на номер іде SMS «зверніться до диспетчера», а диспетчер може
видати посилання з кабінету. Інакше ми б мусили вгадувати, чиї рейси показати.

Доки SMS-шлюз — заглушка (INTEGRATION_SMS_BACKEND=stub, справжніх SMS немає, рішення 28.12.2026), вхід
за кодом вимкнено: sms_login_enabled() — False, сервер не приймає запит коду, а сторінка /driver радить
попросити посилання в диспетчера. Підключать справжній шлюз — вхід за кодом повернеться сам.

Налаштування (необов'язкові, читаються через getattr): DRIVER_LOGIN_CODE_MINUTES (10),
DRIVER_LOGIN_MAX_ATTEMPTS (5), DRIVER_SESSION_DAYS (30, див. DriverAccess).
"""

import datetime
import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass

from django.conf import settings
from django.db import transaction
from django.db.models import F, Func, Value
from django.utils import timezone

from integrations.base import IntegrationError
from integrations.sms import get_sms

from .models import Driver, DriverAccess, DriverLoginCode

log = logging.getLogger(__name__)

CODE_LENGTH = 6

SMS_OFF_TEXT = ("Вхід за номером телефону поки не працює: SMS ще не підключено. "
                "Попросіть посилання у свого диспетчера: він надішле його у Viber чи Telegram.")


def sms_login_enabled() -> bool:
    """Чи можна входити за кодом з SMS: лише коли підключено шлюз, що справді надсилає SMS."""
    try:
        return bool(getattr(get_sms(), "delivers", True))
    except IntegrationError:  # справжній шлюз обрано, але не налаштовано (немає ключа)
        return False


def code_minutes() -> int:
    return int(getattr(settings, "DRIVER_LOGIN_CODE_MINUTES", 10))


def max_attempts() -> int:
    return int(getattr(settings, "DRIVER_LOGIN_MAX_ATTEMPTS", 5))


def normalize_phone(raw: str) -> str | None:
    """Український мобільний у вигляді +380XXXXXXXXX. Приймає «+380 67 123-45-67», «067 123 45 67»,
    «(067)1234567», «380671234567». Не схоже на український номер — None."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 12 and digits.startswith("380"):
        digits = digits[3:]
    elif len(digits) == 11 and digits.startswith("80"):
        digits = digits[2:]
    elif len(digits) == 10 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 9 or digits.startswith("0"):
        return None
    return f"+380{digits}"


def drivers_with_phone(phone: str):
    """Працюючі водії з цим номером у картці (номер у картці може бути записаний з пробілами, дужками)."""
    tail = phone[-9:]
    digits = Func(F("phone"), Value(r"\D"), Value(""), Value("g"), function="REGEXP_REPLACE")
    candidates = (
        Driver.objects.filter(is_active=True, carrier__blocked_at__isnull=True)
        .annotate(phone_digits=digits).filter(phone_digits__endswith=tail)
        .select_related("carrier")
    )
    return [d for d in candidates if normalize_phone(d.phone) == phone]


def _hash(phone: str, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"driver-login:{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def sms_text(code: str) -> str:
    return f"Шлях: код входу {code}. Діє {code_minutes()} хв. Нікому його не повідомляйте."


AMBIGUOUS_TEXT = ("Шлях: номер записано в кількох перевізників, тому вхід за кодом неможливий. "
                  "Зверніться до диспетчера — він надішле посилання.")


def _send(phone: str, text: str) -> None:
    try:
        get_sms().send(phone, text)
    except IntegrationError as e:
        # Водієві не кажемо (відповідь мусить бути однаковою), але в журналі сервера це видно
        log.error("SMS водієві не надіслано: %s", e)


def request_code(phone: str) -> None:
    """Крок 1. Новий код замість попередніх. Нічого не повертає: відповідь однакова для будь-якого номера."""
    now = timezone.now()
    # Прибрати старі записи: вони потрібні лише кілька хвилин
    DriverLoginCode.objects.filter(expires_at__lt=now - datetime.timedelta(days=1)).delete()
    drivers = drivers_with_phone(phone)
    driver = drivers[0] if len(drivers) == 1 else None
    code = "".join(secrets.choice("0123456789") for _ in range(CODE_LENGTH))
    with transaction.atomic():
        DriverLoginCode.objects.filter(phone=phone, used_at__isnull=True).update(used_at=now)
        DriverLoginCode.objects.create(
            phone=phone, driver=driver, code_hash=_hash(phone, code),
            expires_at=now + datetime.timedelta(minutes=code_minutes()),
        )
    if driver is not None:
        _send(phone, sms_text(code))
    elif len(drivers) > 1:
        _send(phone, AMBIGUOUS_TEXT)


class LoginError(Exception):
    """Код не прийнято. Текст — для водія; ``wrong`` — чи це неправильна спроба (рахуємо для обмежень)."""

    def __init__(self, message: str, wrong: bool = False):
        super().__init__(message)
        self.wrong = wrong


EXPIRED = "Код застарів або не запитувався. Запросіть новий."
EXHAUSTED = "Забагато неправильних спроб. Запросіть новий код."


@dataclass(frozen=True)
class LoginResult:
    token: str
    driver: Driver


def verify_code(phone: str, code: str) -> LoginResult:
    """Крок 2. Правильний код — нове посилання водія (попереднє перестає діяти)."""
    now = timezone.now()
    code = re.sub(r"\s", "", str(code or ""))
    # Помилку піднімаємо після транзакції: інакше разом із нею відкотився б і лічильник спроб
    error: LoginError | None = None
    with transaction.atomic():
        entry = (
            DriverLoginCode.objects.select_for_update()
            .filter(phone=phone, used_at__isnull=True, expires_at__gt=now)
            .order_by("-created_at").first()
        )
        if entry is None:
            error = LoginError(EXPIRED)
        elif entry.attempts >= max_attempts():
            error = LoginError(EXHAUSTED)
        else:
            ok = bool(re.fullmatch(r"\d{%d}" % CODE_LENGTH, code)) and hmac.compare_digest(
                entry.code_hash, _hash(phone, code))
            # Номер не водія або водія вже виведено з роботи — код не підходить (та сама відповідь)
            driver = (Driver.objects.select_related("carrier").filter(pk=entry.driver_id, is_active=True,
                                                                      carrier__blocked_at__isnull=True).first()
                      if entry.driver_id else None)
            if ok and driver is not None:
                entry.used_at = now
                entry.save(update_fields=["used_at"])
                token = DriverAccess.issue(driver, None, method=DriverAccess.Method.SMS)
            else:
                entry.attempts += 1
                entry.save(update_fields=["attempts"])
                left = max_attempts() - entry.attempts
                error = LoginError(EXHAUSTED if left <= 0 else f"Неправильний код. Залишилось спроб: {left}.",
                                   wrong=True)
    if error is not None:
        raise error
    return LoginResult(token=token, driver=driver)
