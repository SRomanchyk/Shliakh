"""Сповіщення на сторінці водія і підписка на push (рішення 29.12.2026; notifications/driver.py).

Як і решта сторінки водія — за особистим посиланням /d/<токен>, без облікового запису.
"""

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from notifications import webpush
from notifications.models import DriverNotice, DriverPushSubscription

from .driver_views import _access

RECENT = 20  # скільки останніх сповіщень показати разом із непрочитаними


def _notice(n: DriverNotice) -> dict:
    return {"id": n.id, "kind": n.kind, "text": n.text, "url": n.url, "sound": n.sound, "trip": n.trip_id,
            "created_at": n.created_at, "read_at": n.read_at}


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_notices(request, token):
    """Непрочитані й кілька останніх сповіщень водія; публічний ключ VAPID для підписки на push."""
    acc = _access(token, request)
    qs = DriverNotice.objects.filter(driver=acc.driver)
    unread = list(qs.filter(read_at__isnull=True).order_by("-created_at", "-id")[:50])
    recent = list(qs.filter(read_at__isnull=False).order_by("-created_at", "-id")[:RECENT])
    return Response({
        "unread": [_notice(n) for n in unread],
        "recent": [_notice(n) for n in recent],
        "push_key": webpush.vapid_keys().public_key,
        "push_devices": DriverPushSubscription.objects.filter(
            access=acc, access_hash=acc.token_hash, is_active=True).count(),
    })


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_notices_read(request, token):
    """Позначити прочитаними: {"ids": [...]} або всі непрочитані (без ids)."""
    acc = _access(token, request)
    qs = DriverNotice.objects.filter(driver=acc.driver, read_at__isnull=True)
    ids = request.data.get("ids")
    if ids is not None:
        if not isinstance(ids, list):
            return Response({"ids": ["Очікується список."]}, status=status.HTTP_400_BAD_REQUEST)
        qs = qs.filter(pk__in=[i for i in ids if isinstance(i, int)][:100])
    return Response({"read": qs.update(read_at=timezone.now())})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_push_subscribe(request, token):
    """Підписка браузера (PushSubscription.toJSON()): {endpoint, keys: {p256dh, auth}}."""
    acc = _access(token, request)
    data = request.data if isinstance(request.data, dict) else {}
    endpoint = str(data.get("endpoint") or "").strip()
    keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
    p256dh, auth = str(keys.get("p256dh") or "").strip(), str(keys.get("auth") or "").strip()
    if len(endpoint) > 600 or not webpush.allowed_endpoint(endpoint):
        return Response({"detail": "Цей браузер не підтримує сповіщення платформи. Відкрийте сторінку в Chrome "
                                   "(Android) або в Safari з головного екрана (iPhone)."},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        ok = len(webpush.b64url_decode(p256dh)) == 65 and len(webpush.b64url_decode(auth)) == 16
    except (ValueError, TypeError):
        ok = False
    if not ok or len(p256dh) > 120 or len(auth) > 40:
        return Response({"detail": "Некоректні ключі підписки."}, status=status.HTTP_400_BAD_REQUEST)
    DriverPushSubscription.objects.update_or_create(endpoint=endpoint, defaults={
        "access": acc, "access_hash": acc.token_hash, "p256dh": p256dh, "auth": auth, "is_active": True,
        "disabled_reason": "", "failures": 0,
        "user_agent": str(request.headers.get("User-Agent") or "")[:200],
    })
    return Response({"ok": True})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_push_unsubscribe(request, token):
    acc = _access(token, request)
    endpoint = str((request.data or {}).get("endpoint") or "").strip()
    n = DriverPushSubscription.objects.filter(access=acc, endpoint=endpoint, is_active=True).update(
        is_active=False, disabled_reason="вимкнено на телефоні")
    return Response({"ok": True, "disabled": n})
