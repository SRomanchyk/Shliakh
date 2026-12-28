"""Вхід у кабінет (П-5): пошта й пароль. КЕП підключимо, коли буде договір із постачальником.
Тут же підтвердження пошти (П-4) і відновлення пароля — листи й токени в `accounts.email_flows`.

Демо-вхід без пароля — лише в режимі розробки (DEBUG) і лише для вигаданих демо-користувачів
з адресами на .example. На робочому сервері ці адреси відповідають «не знайдено».
"""

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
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


# --- Відновлення пароля (П-5) ----------------------------------------------------------------

RESET_SENT = (
    "Якщо ця пошта зареєстрована на платформі, ми надіслали на неї лист із посиланням для нового пароля. "
    "Перевірте пошту, зокрема папку «Спам»."
)
RESET_INVALID = (
    "Посилання недійсне: строк дії минув, пароль за ним уже змінено або його скопійовано не повністю. "
    "Попросіть нове посилання на сторінці «Забули пароль?»."
)


@api_view(["POST"])
@permission_classes([AllowAny])
def password_reset_request(request):
    """«Забули пароль?»: відповідь однакова, чи є така пошта, чи ні, — щоб не розкривати, хто зареєстрований.
    Заблокованому оператором лист не надсилаємо (відповідь та сама)."""
    check_csrf(request)
    email = request.data.get("email")
    email = email.strip() if isinstance(email, str) else ""
    ip, mail = throttle.by_ip(request), throttle.by_email(email)
    throttle.ensure_allowed((throttle.RESET_EMAIL, mail), (throttle.RESET_IP, ip), what="Забагато запитів.")
    if not email:
        return Response({"detail": "Вкажіть пошту, з якою входите в кабінет."}, status=status.HTTP_400_BAD_REQUEST)
    throttle.RESET_EMAIL.fail(mail)
    throttle.RESET_IP.fail(ip)
    user = get_user_model().objects.filter(email__iexact=email).first()
    if user is not None and email_flows.can_reset_password(user):
        email_flows.send_password_reset_email(user)
    return Response({"ok": True, "detail": RESET_SENT})


def _reset_user(request):
    ip = throttle.by_ip(request)
    throttle.ensure_allowed((throttle.RESET_TOKEN_IP, ip))
    token = request.data.get("token") if request.method == "POST" else request.query_params.get("token")
    user = email_flows.user_from_reset_token(token if isinstance(token, str) else "")
    if user is None:
        throttle.RESET_TOKEN_IP.fail(ip)
    return user


@api_view(["GET"])
@permission_classes([AllowAny])
def password_reset_check(request):
    """Сторінка нового пароля спершу перевіряє посилання — щоб не просити пароль даремно."""
    user = _reset_user(request)
    if user is None:
        return Response({"detail": RESET_INVALID}, status=status.HTTP_400_BAD_REQUEST)
    return Response({"ok": True, "email": user.email})


@api_view(["POST"])
@permission_classes([AllowAny])
def password_reset_confirm(request):
    """Новий пароль двічі → перевірка валідаторами Django → збереження.

    Зі зміною пароля змінюється підпис сесії, тож Django сам завершує всі інші входи цього
    користувача (і посилання стає недійсним). Посилання з листа доводить, що пошта — його,
    тож заодно позначаємо її підтвердженою."""
    check_csrf(request)
    user = _reset_user(request)
    if user is None:
        return Response({"detail": RESET_INVALID}, status=status.HTTP_400_BAD_REQUEST)
    password = request.data.get("password")
    password2 = request.data.get("password2")
    password = password if isinstance(password, str) else ""
    errors = {}
    if not password:
        errors["password"] = ["Придумайте новий пароль."]
    else:
        try:
            validate_password(password, user)
        except ValidationError as e:
            errors["password"] = list(e.messages)
    if password != password2:
        errors["password2"] = ["Паролі не збігаються."]
    if errors:
        return Response({"detail": next(iter(errors.values()))[0], "errors": errors},
                        status=status.HTTP_400_BAD_REQUEST)
    user.set_password(password)
    fields = ["password"]
    if not user.email_verified:
        user.email_verified = True
        fields.append("email_verified")
    user.save(update_fields=fields)
    throttle.LOGIN_EMAIL.reset(throttle.by_email(user.email))
    log(user, "password_reset", user, f"Пароль {user.email} змінено за посиланням із листа; інші входи завершено",
        company=_company(user))
    return Response({"ok": True, "email": user.email, "detail": "Пароль змінено. Увійдіть з новим паролем."})
