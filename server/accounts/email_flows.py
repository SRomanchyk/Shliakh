"""Листи з посиланнями: підтвердження пошти (П-4) і відновлення пароля (П-5).

Посилання ведуть на сторінки кабінетів Next.js; адресу сайту беремо з налаштування SITE_URL
(у розробці — http://localhost:3000). Адресу з запиту (Origin, Host) навмисно не беремо: інакше
сторонній міг би попросити лист для чужої пошти з посиланням на свій сайт і перехопити токен.

Токени без нових таблиць:
- підтвердження пошти — підпис `django.core.signing` з user id і поштою, діє 3 доби;
  стає недійсним, якщо пошту змінено;
- відновлення пароля — `default_token_generator` Django: діє PASSWORD_RESET_TIMEOUT (1 доба, config/settings.py)
  і стає недійсним одразу після зміни пароля або нового входу.
"""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

PLATFORM = "Шлях"
VERIFY_SALT = "shliakh.accounts.verify-email"
VERIFY_MAX_AGE = 3 * 24 * 60 * 60  # 3 доби


def site_url() -> str:
    return getattr(settings, "SITE_URL", "http://localhost:3000").rstrip("/")


def _send(template: str, subject: str, user, link: str, **extra) -> bool:
    """Лист простим текстом. Без налаштованої пошти Django друкує його в консоль сервера."""
    body = render_to_string(
        f"accounts/email/{template}.txt",
        {"user": user, "link": link, "platform": PLATFORM, "site": site_url(), **extra},
    )
    try:
        send_mail(f"{subject} — «{PLATFORM}»", body, settings.DEFAULT_FROM_EMAIL, [user.email])
        return True
    except Exception:  # noqa: BLE001 — лист не пішов; людина може натиснути «Надіслати ще раз»
        return False


# --- Підтвердження пошти ---------------------------------------------------------------------

def verification_token(user) -> str:
    return signing.dumps({"u": user.pk, "e": user.email.lower()}, salt=VERIFY_SALT, compress=True)


class TokenExpired(Exception):
    pass


def user_from_verification_token(token: str):
    """Користувач за посиланням із листа; None — посилання підроблене або пошту вже змінено.
    Строк минув — TokenExpired (щоб пояснити людині, що робити)."""
    try:
        data = signing.loads(token or "", salt=VERIFY_SALT, max_age=VERIFY_MAX_AGE)
    except signing.SignatureExpired:
        raise TokenExpired
    except signing.BadSignature:
        return None
    if not isinstance(data, dict):
        return None
    user = get_user_model().objects.filter(pk=data.get("u")).first()
    if user is None or user.email.lower() != data.get("e"):
        return None
    return user


def send_verification_email(user) -> bool:
    link = f"{site_url()}/verify-email/{verification_token(user)}"
    return _send("verify_email", "Підтвердьте пошту", user, link, days=VERIFY_MAX_AGE // 86400)


# --- Відновлення пароля ----------------------------------------------------------------------

def reset_token(user) -> str:
    """Один рядок для адреси: id користувача і токен Django через крапку (крапки немає в жодному з них)."""
    return f"{urlsafe_base64_encode(force_bytes(user.pk))}.{default_token_generator.make_token(user)}"


def user_from_reset_token(token: str):
    """Користувач, якому можна задати новий пароль за цим посиланням; інакше None.
    Заблокований оператором чи вимкнений обліковий запис пароль не відновлює."""
    uid, _, raw = (token or "").partition(".")
    try:
        pk = int(force_str(urlsafe_base64_decode(uid)))
    except (TypeError, ValueError, OverflowError, UnicodeDecodeError):
        return None
    user = get_user_model().objects.filter(pk=pk).first()
    if user is None or not user.is_active or user.blocked_at is not None:
        return None
    return user if default_token_generator.check_token(user, raw) else None


def can_reset_password(user) -> bool:
    return user.is_active and user.blocked_at is None and user.has_usable_password()


def send_password_reset_email(user) -> bool:
    days = max(1, settings.PASSWORD_RESET_TIMEOUT // 86400)
    link = f"{site_url()}/reset-password/{reset_token(user)}"
    return _send("password_reset", "Відновлення пароля", user, link, days=days)
