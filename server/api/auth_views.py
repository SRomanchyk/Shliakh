"""Вхід у кабінет (П-5): пошта й пароль. КЕП підключимо, коли буде договір із постачальником.
Тут же підтвердження пошти (П-4) — листи й токени в `accounts.email_flows`.

Демо-вхід без пароля — лише в режимі розробки (DEBUG) і лише для вигаданих демо-користувачів
з адресами на .example. На робочому сервері ці адреси відповідають «не знайдено».
"""

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.http import Http404
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from accounts import email_flows, throttle
from accounts.services import blocked_notice
from audit.services import log
from companies.models import Membership

DEMO_DOMAIN = ".example"


def check_csrf(request):
    """DRF перевіряє CSRF лише для тих, хто вже ввійшов; для входу перевіряємо самі."""
    SessionAuthentication().enforce_csrf(request)


@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf(request):
    """Видає cookie з токеном CSRF (захист від підроблених запитів з чужих сайтів)."""
    return Response({"ok": True})


@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request):
    check_csrf(request)
    email = (request.data.get("email") or "").strip()
    password = request.data.get("password") or ""
    # Захист від перебору: 5 невдалих спроб на пошту і 20 з однієї IP за 15 хв → 429.
    ip, mail = throttle.by_ip(request), throttle.by_email(email)
    throttle.ensure_allowed((throttle.LOGIN_EMAIL, mail), (throttle.LOGIN_IP, ip))
    # Пошту порівнюємо без огляду на великі й малі літери.
    known = get_user_model().objects.filter(email__iexact=email).values_list("email", flat=True).first()
    user = authenticate(request, email=known or email, password=password)
    if user is None:
        # Заблокованому оператором (ОП-2) пояснюємо причину — але лише після правильного пароля,
        # щоб сторонній не дізнавався про блокування за самою поштою.
        blocked = get_user_model().objects.filter(email=known, blocked_at__isnull=False).first() if known else None
        if blocked is not None and blocked.check_password(password):
            return Response({"detail": blocked_notice(blocked)}, status=status.HTTP_403_FORBIDDEN)
        throttle.LOGIN_EMAIL.fail(mail)
        throttle.LOGIN_IP.fail(ip)
        return Response({"detail": "Невірна пошта або пароль."}, status=status.HTTP_400_BAD_REQUEST)
    throttle.LOGIN_EMAIL.reset(mail)
    login(request, user)
    return Response({"ok": True})


@api_view(["POST"])
@permission_classes([AllowAny])
def logout_view(request):
    logout(request)
    return Response({"ok": True})


def _demo_only():
    if not settings.DEBUG:
        raise Http404


@api_view(["GET"])
@permission_classes([AllowAny])
def demo_users(request):
    """Список демо-користувачів для кнопок «Увійти як…» на сторінці входу."""
    _demo_only()
    rows = (
        Membership.objects.filter(is_active=True, user__email__endswith=DEMO_DOMAIN, user__is_active=True)
        .select_related("user", "company").order_by("company__name")
    )
    return Response([
        {
            "email": m.user.email,
            "name": f"{m.user.first_name} {m.user.last_name}".strip(),
            "position": m.get_position_display(),
            "company": str(m.company),
            "roles": m.company.roles,
        }
        for m in rows
    ])


@api_view(["POST"])
@permission_classes([AllowAny])
def demo_login(request):
    _demo_only()
    check_csrf(request)
    email = (request.data.get("email") or "").strip().lower()
    if not email.endswith(DEMO_DOMAIN):
        raise Http404
    user = get_user_model().objects.filter(email=email, is_active=True).first()
    if user is None:
        raise Http404
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return Response({"ok": True})


# --- Підтвердження пошти (П-4) ---------------------------------------------------------------

VERIFY_INVALID = (
    "Посилання недійсне: можливо, його скопійовано не повністю або пошту вже змінено. "
    "Увійдіть у кабінет і натисніть «Надіслати ще раз»."
)
VERIFY_EXPIRED = "Строк дії посилання минув. Увійдіть у кабінет і натисніть «Надіслати ще раз» — надішлемо нове."


def _company(user):
    m = user.memberships.select_related("company").first()
    return m.company if m else None


@api_view(["POST"])
@permission_classes([AllowAny])
def verify_email(request):
    """Посилання з листа: позначити пошту підтвердженою. Входити для цього не потрібно."""
    check_csrf(request)
    ip = throttle.by_ip(request)
    throttle.ensure_allowed((throttle.VERIFY_TOKEN_IP, ip))
    try:
        user = email_flows.user_from_verification_token(request.data.get("token") or "")
    except email_flows.TokenExpired:
        return Response({"detail": VERIFY_EXPIRED, "expired": True}, status=status.HTTP_400_BAD_REQUEST)
    if user is None:
        throttle.VERIFY_TOKEN_IP.fail(ip)
        return Response({"detail": VERIFY_INVALID}, status=status.HTTP_400_BAD_REQUEST)
    if user.email_verified:
        return Response({"ok": True, "already": True, "email": user.email})
    user.email_verified = True
    user.save(update_fields=["email_verified"])
    log(user, "email_verified", user, f"Пошту {user.email} підтверджено за посиланням із листа", company=_company(user))
    return Response({"ok": True, "already": False, "email": user.email})


@api_view(["POST"])
@permission_classes([IsAuthenticated])  # і працівникам заблокованої компанії — це не дія угоди
def resend_verification(request):
    """«Надіслати ще раз» з банера в кабінеті: не більше 3 листів за 15 хв."""
    check_csrf(request)
    user = request.user
    if user.email_verified:
        return Response({"detail": "Пошту вже підтверджено."}, status=status.HTTP_400_BAD_REQUEST)
    mail = throttle.by_email(user.email)
    throttle.ensure_allowed((throttle.VERIFY_RESEND, mail), what="Лист уже надіслано кілька разів.")
    throttle.VERIFY_RESEND.fail(mail)
    sent = email_flows.send_verification_email(user)
    if not sent:
        return Response(
            {"detail": "Не вдалося надіслати лист. Спробуйте пізніше або зверніться до оператора платформи."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return Response({"ok": True, "email": user.email})
