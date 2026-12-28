"""Захист від перебору (знахідка 5): обмеження частоти невдалих спроб без нових пакетів.

Лічильники живуть у кеші Django (`django.core.cache`). Ключ — дія + IP або дія + e-mail.
Поки лічильник не перевищив межу, запит обробляється як звичайно; після межі — відповідь 429
з поясненням, скільки чекати. Вікно рахується від першої невдалої спроби.

Важливо для робочого сервера: кеш за замовчуванням живе в пам'яті одного процесу. Якщо сервер
запущено в кілька процесів, потрібен спільний кеш (Redis) — інакше кожен процес рахує окремо.
"""

import hashlib
import ipaddress
import time

from django.core.cache import cache
from rest_framework import status
from rest_framework.exceptions import APIException

# Адреси, від яких приймаємо X-Forwarded-For: проксі Next.js на тому самому комп'ютері.
TRUSTED_PROXIES = {"127.0.0.1", "::1"}


def client_ip(request) -> str:
    """IP відвідувача. За проксі Next.js (запит приходить з 127.0.0.1) беремо останню адресу
    з X-Forwarded-For — її дописав наш проксі; адреси, які підставив сам відвідувач, стоять раніше."""
    remote = request.META.get("REMOTE_ADDR", "") or "unknown"
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if remote in TRUSTED_PROXIES and forwarded:
        last = forwarded.split(",")[-1].strip()
        try:
            return str(ipaddress.ip_address(last))
        except ValueError:
            return remote
    return remote


def by_ip(request) -> tuple[str, str]:
    return ("ip", client_ip(request))


def by_email(email: str) -> tuple[str, str]:
    return ("email", (email or "").strip().lower())


class Limiter:
    """Межа: не більше `limit` невдалих спроб за `window` секунд для кожного ключа
    (ключ — `by_ip(request)` або `by_email(пошта)`)."""

    def __init__(self, scope: str, limit: int, window: int = 15 * 60):
        self.scope, self.limit, self.window = scope, limit, window

    def _key(self, ident: tuple[str, str]) -> str:
        kind, value = ident
        digest = hashlib.sha256(value.encode()).hexdigest()[:32]  # пошту й IP у ключ відкрито не пишемо
        return f"shliakh:throttle:{self.scope}:{kind}:{digest}"

    def wait_seconds(self, ident) -> int:
        """Скільки секунд лишилося чекати; 0 — можна пробувати."""
        entry = cache.get(self._key(ident))
        left = entry["until"] - time.time() if entry else 0
        if entry and entry["count"] >= self.limit and left > 0:
            return int(left) + 1
        return 0

    def fail(self, ident) -> None:
        now = time.time()
        key = self._key(ident)
        entry = cache.get(key)
        if not entry or entry["until"] <= now:
            entry = {"count": 0, "until": now + self.window}
        entry["count"] += 1
        cache.set(key, entry, timeout=max(1, int(entry["until"] - now)))

    def reset(self, ident) -> None:
        cache.delete(self._key(ident))


class TooManyAttempts(APIException):
    """429 з людським поясненням; заголовок Retry-After додає обробник помилок DRF (за `wait`)."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    default_code = "throttled"

    def __init__(self, wait: int, what: str = "Забагато невдалих спроб."):
        self.wait = wait
        minutes = max(1, (wait + 59) // 60)
        super().__init__(f"{what} З міркувань безпеки спробуйте знову за {minutes} хв.")


def ensure_allowed(*checks: tuple[Limiter, tuple[str, str]], what: str = "Забагато невдалих спроб.") -> None:
    """Якщо хоч одну межу перевищено — TooManyAttempts (відповідь 429)."""
    wait = max((limiter.wait_seconds(ident) for limiter, ident in checks), default=0)
    if wait:
        raise TooManyAttempts(wait, what)


# Межі для кожної дії (15 хвилин). За e-mail — щоб не перебирали пароль однієї людини; за IP — щоб
# з однієї адреси не перебирали багато пошт. IP-межа більша: за однією адресою буває цілий офіс.
LOGIN_EMAIL = Limiter("login-email", limit=5)
LOGIN_IP = Limiter("login-ip", limit=20)
REGISTER_IP = Limiter("register-ip", limit=10)      # будь-які спроби реєстрації з однієї IP
INVITATION_IP = Limiter("invitation-ip", limit=10)  # недійсні посилання й невдалі прийняття
DRIVER_TOKEN_IP = Limiter("driver-token-ip", limit=20)  # недійсні посилання водія
# Пошта й пароль (П-4, П-5). Тут рахуємо кожен запит, а не лише невдалі: кожен надсилає лист.
VERIFY_RESEND = Limiter("verify-resend", limit=3)   # «Надіслати ще раз» — 3 листи на пошту за 15 хв
VERIFY_TOKEN_IP = Limiter("verify-token-ip", limit=20)  # недійсні посилання підтвердження
RESET_EMAIL = Limiter("reset-email", limit=3)       # «Забули пароль?» — 3 листи на пошту за 15 хв
RESET_IP = Limiter("reset-ip", limit=10)            # і 10 запитів з однієї IP
RESET_TOKEN_IP = Limiter("reset-token-ip", limit=20)  # недійсні посилання відновлення
