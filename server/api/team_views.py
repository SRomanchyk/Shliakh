"""Колеги компанії (С-2) і прийняття запрошення за посиланням.

Список колег бачить кожен працівник компанії; запрошувати, вимикати й вмикати доступ,
змінювати посаду й права адміністратора, звільняти, відкликати запрошення — лише адміністратор
компанії (`Membership.is_admin`). У компанії завжди лишається хоча б один активний адміністратор.
Чужий запис для користувача не існує: за прямим посиланням — «не знайдено».
"""

from django.contrib.auth import login
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts import email_flows, throttle
from companies import services
from companies.models import Invitation, Membership

from . import access
from .actions import validation_errors
from .auth_views import check_csrf


def _my_membership(request) -> Membership:
    m = access.membership(request.user)
    if m is None:
        raise PermissionDenied("Ви не працюєте в жодній компанії на платформі.")
    return m


def _admin(request) -> Membership:
    m = _my_membership(request)
    if not m.is_admin:
        raise PermissionDenied("Керувати колегами може лише адміністратор компанії.")
    access.require_not_blocked(m.company)
    return m


def _member(m: Membership, me: Membership) -> dict:
    u = m.user
    return {
        "id": m.id,
        "name": " ".join(p for p in (u.last_name, u.first_name) if p) or u.email,
        "email": u.email,
        "phone": u.phone,
        "position": m.position,
        "position_display": m.get_position_display(),
        "is_admin": m.is_admin,
        "can_sign": m.can_sign,
        "is_active": m.is_active,
        "is_me": m.id == me.id,
        "created_at": m.created_at,
        "last_login": u.last_login,
    }


def _invitation(inv: Invitation) -> dict:
    return {
        "id": inv.id,
        "email": inv.email,
        "position": inv.position,
        "position_display": inv.get_position_display(),
        "invited_by": str(inv.invited_by) if inv.invited_by else "",
        "created_at": inv.created_at,
        "expires_at": inv.expires_at,
        "status": inv.status,
        "status_display": inv.status_display,
    }


@api_view(["GET"])
def team(request):
    """Колеги й запрошення, що ще не прийняті (чекають, прострочені або відкликані за останній час)."""
    me = _my_membership(request)
    members = Membership.objects.filter(company=me.company).select_related("user").order_by(
        "-is_active", "user__last_name", "user__first_name"
    )
    invitations = me.company.invitations.filter(accepted_at=None).select_related("invited_by")[:30]
    return Response({
        "company": str(me.company),
        "can_manage": me.is_admin,
        "positions": [{"value": v, "label": label} for v, label in Membership.Position.choices],
        "members": [_member(m, me) for m in members],
        "invitations": [_invitation(i) for i in invitations],
    })


@api_view(["POST"])
@validation_errors
def invite(request):
    """Запросити колегу за e-mail. Посилання повертаємо один раз — щоб скопіювати й надіслати самому."""
    me = _admin(request)
    inv, token = services.invite_colleague(me.company, request.user, request.data.get("email"),
                                           request.data.get("position") or "")
    path = f"/invite/{token}"
    # Адреса кабінетів — лише з налаштування SITE_URL, як у листах підтвердження пошти: адресу із запиту
    # (Origin, Host) підставити легко, і лист від платформи вів би на чужий сайт (аудит безпеки).
    link = f"{email_flows.site_url()}{path}"
    sent = services.send_invitation_email(inv, link)
    return Response({"invitation": _invitation(inv), "path": path, "email_sent": sent},
                    status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def revoke_invitation(request, pk):
    me = _admin(request)
    inv = get_object_or_404(Invitation.objects.filter(company=me.company), pk=pk)
    services.revoke_invitation(inv, request.user)
    return Response({"ok": True})


@api_view(["POST"])
@validation_errors
def set_member_access(request, pk, action):
    """Вимкнути або ввімкнути доступ колеги (action = disable | enable)."""
    if action not in ("disable", "enable"):
        raise Http404
    me = _admin(request)
    member = get_object_or_404(Membership.objects.filter(company=me.company).select_related("user"), pk=pk)
    services.set_member_active(member, action == "enable", request.user)
    return Response({"ok": True})


def _bool(value, field="is_admin"):
    if value is None or isinstance(value, bool):
        return value
    if str(value).lower() in ("1", "true", "так"):
        return True
    if str(value).lower() in ("0", "false", "ні"):
        return False
    raise ValidationError({field: "Очікується так або ні."})


@api_view(["POST"])
@validation_errors
def update_member(request, pk):
    """Посада колеги, права адміністратора компанії й право підпису: {position?, is_admin?, can_sign?}."""
    me = _admin(request)
    member = get_object_or_404(Membership.objects.filter(company=me.company).select_related("user", "company"), pk=pk)
    services.change_member(member, request.user, position=request.data.get("position"),
                           is_admin=_bool(request.data.get("is_admin")),
                           can_sign=_bool(request.data.get("can_sign"), "can_sign"))
    return Response({"ok": True})


@api_view(["POST"])
@validation_errors
def dismiss_member(request, pk):
    """Звільнити колегу з компанії (обліковий запис лишається, але без доступу до кабінету)."""
    me = _admin(request)
    member = get_object_or_404(Membership.objects.filter(company=me.company).select_related("user", "company"), pk=pk)
    services.dismiss_member(member, request.user)
    return Response({"ok": True})


# --- Публічне: прийняття запрошення за посиланням -----------------------------------------------

def _pending(request, token: str) -> Invitation:
    """Чинне запрошення. Недійсні посилання рахуємо: до 10 невдач з однієї IP за 15 хв, далі 429."""
    ip = throttle.by_ip(request)
    throttle.ensure_allowed((throttle.INVITATION_IP, ip))
    inv = Invitation.find(token)
    if inv is None:
        throttle.INVITATION_IP.fail(ip)
        raise Http404("Запрошення недійсне: термін минув, його відкликали або вже прийняли. "
                      "Попросіть адміністратора компанії надіслати нове.")
    return inv


@api_view(["GET"])
@permission_classes([AllowAny])
def invitation_view(request, token):
    inv = _pending(request, token)
    return Response({
        "company": str(inv.company),
        "email": inv.email,
        "position_display": inv.get_position_display(),
        "invited_by": str(inv.invited_by) if inv.invited_by else "",
        "expires_at": inv.expires_at,
        # Уже є обліковий запис без компанії — приймає запрошення своїм паролем.
        "existing_account": services.existing_account(inv.email) is not None,
    })


@api_view(["POST"])
@permission_classes([AllowAny])
def accept_invitation(request, token):
    """Ім'я, прізвище й пароль → обліковий запис і членство в компанії; одразу входимо в кабінет."""
    check_csrf(request)
    inv = _pending(request, token)
    try:
        user = services.accept_invitation(inv, request.data.get("first_name"), request.data.get("last_name"),
                                          request.data.get("password"))
    except ValidationError as e:
        throttle.INVITATION_IP.fail(throttle.by_ip(request))  # напр. невірний пароль наявного запису
        if hasattr(e, "error_dict"):
            errors = {k: [str(m) for m in v] for k, v in e.message_dict.items()}
            return Response({"detail": next(iter(errors.values()))[0], "errors": errors},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": " ".join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return Response({"ok": True})
