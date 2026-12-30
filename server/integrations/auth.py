"""Вхід облікової системи за ключем API компанії: заголовок ``Authorization: Api-Key shl_…``.

Ключ діє лише на ``/api/v1/…`` (у кабінетах — звичайний вхід) і дає рівно те, що бачить компанія ключа:
усі вибірки йдуть через ті самі функції ``api/access.py``. Права першого етапу — лише читання (GET).
"""

from datetime import timedelta

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import ApiKey

KEYWORD = b"api-key"
TOUCH_EVERY = timedelta(minutes=1)  # «востаннє використано» оновлюємо не частіше — менше записів у базу


class ApiKeyPrincipal:
    """«Користувач» запиту з ключем: компанія ключа замість людини.

    Підставляє в ``api/access.py`` готовий набір компаній (лише компанія ключа). Посади немає, тож
    дії за посадами (``access.can``) заборонені; суми (``sees_money``) облікова система бачить — вона
    для того й підключається, а ключ створює лише адміністратор компанії.
    """

    is_authenticated = True
    is_active = True
    is_anonymous = False
    is_staff = False
    is_superuser = False
    pk = id = None
    is_api_key = True

    def __init__(self, key: ApiKey):
        self.api_key = key
        self.company = key.company
        self._shliakh_company_ids = {key.company_id}
        self._shliakh_membership = None
        self._shliakh_money = True

    def __str__(self):
        return f"ключ API «{self.api_key.name}» ({self.company})"


class ApiKeyAuthentication(BaseAuthentication):
    def authenticate(self, request):
        auth = get_authorization_header(request).split()
        if not auth or auth[0].lower() != KEYWORD:
            return None
        if len(auth) != 2:
            raise AuthenticationFailed("Заголовок має бути таким: Authorization: Api-Key <ключ>.")
        try:
            raw = auth[1].decode()
        except UnicodeError as e:
            raise AuthenticationFailed("Ключ API недійсний.") from e
        key = ApiKey.find(raw)
        if key is None:
            raise AuthenticationFailed("Ключ API недійсний або відкликаний.")
        now = timezone.now()
        if key.last_used_at is None or now - key.last_used_at > TOUCH_EVERY:
            ApiKey.objects.filter(pk=key.pk).update(last_used_at=now)
            key.last_used_at = now
        return ApiKeyPrincipal(key), key

    def authenticate_header(self, request):
        return "Api-Key"


class ApiKeyReadOnly(BasePermission):
    """Лише запити з ключем і лише читання."""

    message = "Ключ API першого етапу — лише для читання (GET)."

    def has_permission(self, request, view):
        if not isinstance(request.auth, ApiKey):
            self.message = "Потрібен ключ API компанії: Authorization: Api-Key <ключ>."
            return False
        return request.method in SAFE_METHODS and request.auth.scope == ApiKey.Scope.READ
