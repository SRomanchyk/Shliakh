"""Автозаповнення реквізитів за кодом ЄДРПОУ / РНОКПП (П-4 реєстрація, С-1 реквізити компанії).

``GET /api/registry/lookup/?code=…`` — без входу (сторінка реєстрації) і з входом (кабінет).
Кожен запит до платного сервісу коштує грошей і відкриває дані реєстру, тому рахуємо кожен
правильний запит: без входу — за IP, з входом — за користувачем.

Відповідь завжди 200 (крім неправильного коду й перевищення частоти): кабінет показує тихе
пояснення й лишає поля для ручного введення, навіть якщо сервіс не підключено чи не відповів.
"""

from dataclasses import asdict

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts import throttle
from integrations import registry

# Межі за 15 хвилин. Ті самі лічильники, що й для входу, але окремі ключі.
LOOKUP_IP = throttle.Limiter("registry-lookup-ip", limit=10)
LOOKUP_USER = throttle.Limiter("registry-lookup-user", limit=30)

NOT_CONNECTED_HINT = "Автозаповнення з ЄДР ще не підключено — заповніть вручну."


def serialize(result: registry.LookupResult) -> dict:
    company = asdict(result.company) if result.company else None
    if company:
        company.pop("extra", None)
        company["state_label"] = registry.STATE_LABELS.get(company["state_code"], company["state"])
    connected = result.status != registry.NOT_CONNECTED
    return {
        "connected": connected,
        "status": result.status,
        "provider": result.provider,
        # Причину «не підключено» (назву змінної) бачить лише сервер; людині — коротко.
        "message": result.message if connected else NOT_CONNECTED_HINT,
        "company": company,
    }


@api_view(["GET"])
@permission_classes([AllowAny])
def lookup(request):
    if request.user.is_authenticated:
        checks = [(LOOKUP_USER, ("user", str(request.user.pk)))]
    else:
        checks = [(LOOKUP_IP, throttle.by_ip(request))]
    throttle.ensure_allowed(*checks, what="Забагато запитів до ЄДР.")

    code = (request.query_params.get("code") or "").replace(" ", "")
    try:
        code = registry.check_code(code)
    except registry.IntegrationError as exc:
        return Response({"detail": str(exc), "errors": {"code": [str(exc)]}}, status=status.HTTP_400_BAD_REQUEST)

    for limiter, ident in checks:
        limiter.fail(ident)
    return Response(serialize(registry.lookup_company(code)))
