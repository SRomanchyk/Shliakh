"""Сповіщення (С-4): мої сповіщення, лічильник непрочитаних, позначка «прочитано», налаштування e-mail.

Лише власні сповіщення користувача й лише від компаній, де він працює зараз. Працює й для заблокованої компанії: прочитати сповіщення —
не зміна даних угоди, тому центральна перевірка NotBlocked тут не потрібна.
"""

from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from notifications.models import Notification, NotificationSettings

from . import access
from .pagination import page_of

LIMIT = 50


def _mine(request):
    """Свої сповіщення лише від компаній, де людина досі працює. Звільненому чи вимкненому працівникові
    старі сповіщення (тексти про рейси, суми) більше не видно (рішення 28.12.2026); нові й так не
    створюються (notifications.services.recipients)."""
    return Notification.objects.filter(user=request.user, company_id__in=access.company_ids(request.user))


def _unread(request) -> int:
    return _mine(request).filter(read_at__isnull=True).count()


def _item(n: Notification) -> dict:
    return {
        "id": n.id, "kind": n.kind, "kind_display": n.get_kind_display(), "text": n.text, "link": n.link,
        "urgent": n.urgent, "read_at": n.read_at, "created_at": n.created_at,
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def notifications(request):
    """Непрочитані спершу, далі новіші. Без ?limit= — останні 50 (дзвіночок у шапці);
    з ?limit=&offset= — сторінка й загальна кількість (count). ?unread=1 — лише непрочитані."""
    qs = _mine(request)
    if request.query_params.get("unread") in ("1", "true"):
        qs = qs.filter(read_at__isnull=True)
    qs = qs.order_by(F("read_at").asc(nulls_first=True), "-created_at", "-id")
    rows, meta = page_of(request, qs)
    if rows is None:
        return Response({"unread": _unread(request), "items": [_item(n) for n in qs[:LIMIT]]})
    return Response({"unread": _unread(request), "items": [_item(n) for n in rows], **meta})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def unread_count(request):
    return Response({"unread": _unread(request)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def mark_read(request, pk):
    n = get_object_or_404(_mine(request), pk=pk)
    if n.read_at is None:
        n.read_at = timezone.now()
        n.save(update_fields=["read_at"])
    return Response({"ok": True, "unread": _unread(request)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def mark_all_read(request):
    _mine(request).filter(read_at__isnull=True).update(read_at=timezone.now())
    return Response({"ok": True, "unread": 0})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def notification_settings(request):
    """Чи надсилати сповіщення на e-mail (типово — так)."""
    if request.method == "POST":
        value = request.data.get("email")
        if not isinstance(value, bool):
            return Response({"detail": "Вкажіть email: true або false."}, status=400)
        NotificationSettings.objects.update_or_create(user=request.user, defaults={"email": value})
    return Response({"email": NotificationSettings.wants_email(request.user), "address": request.user.email})
