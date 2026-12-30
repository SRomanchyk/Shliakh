"""Кабінет «Компанія → Інтеграції»: ключі API, підписки на події, журнал відправлень, зовнішні коди.

Ключі й підписки керує лише адміністратор компанії. Зовнішні коди бачать усі працівники компанії,
додають і видаляють ті, хто бачить суми (керівник, логіст, бухгалтер) — зазвичай це бухгалтер, що
зіставляє записи зі своєю BAS. Кожна дія з ключем чи підпискою — у журналі дій (audit).
"""

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from api import access
from audit.services import log
from billing.models import Invoice
from companies import roles as perm
from points.models import Point

from . import webhooks
from .models import ApiKey, Event, ExternalRef, ObjectType, System, WebhookDelivery, WebhookSubscription

MAX_KEYS = 20
MAX_WEBHOOKS = 10
LAST_DELIVERIES = 30
ADMIN_ONLY = "Інтеграції налаштовує лише адміністратор компанії."
REFS_DENIED = "Зовнішні коди змінюють керівник, логіст або бухгалтер."


def _company(user):
    m = access.membership(user)
    if m is None:
        raise PermissionDenied("Ви не працюєте в жодній компанії.")
    return m.company


def _admin_company(user):
    company = _company(user)
    if not access.can(user, perm.TEAM):  # «адміністратор компанії» (компанія з однієї людини — теж)
        raise PermissionDenied(ADMIN_ONLY)
    return company


def _key(k: ApiKey) -> dict:
    return {"id": k.id, "name": k.name, "scope": k.scope, "scope_display": k.get_scope_display(),
            "prefix": k.key_prefix, "created_at": k.created_at,
            "created_by": k.created_by.get_full_name() if k.created_by_id else "",
            "last_used_at": k.last_used_at, "revoked_at": k.revoked_at, "is_active": k.is_active}


def _webhook(w: WebhookSubscription) -> dict:
    return {"id": w.id, "url": w.url, "events": list(w.events or []), "is_active": w.is_active,
            "secret_hint": w.secret_hint, "created_at": w.created_at,
            "created_by": w.created_by.get_full_name() if w.created_by_id else ""}


def _delivery(d: WebhookDelivery) -> dict:
    return {"id": d.id, "event": d.event, "event_display": d.get_event_display(), "url": d.subscription.url,
            "state": d.state, "state_display": d.get_state_display(), "attempts": d.attempts,
            "created_at": d.created_at, "next_attempt_at": d.next_attempt_at, "sent_at": d.sent_at,
            "last_status": d.last_status, "last_error": d.last_error}


def _choices(cls) -> list[dict]:
    return [{"value": v, "label": label} for v, label in cls.choices]


@api_view(["GET"])
def overview(request):
    """Усе для вкладки «Інтеграції» одним запитом."""
    company = _admin_company(request.user)
    return Response({
        "webhooks_enabled": webhooks.enabled(),
        "events": _choices(Event),
        "keys": [_key(k) for k in company.api_keys.select_related("created_by")],
        "webhooks": [_webhook(w) for w in company.webhooks.select_related("created_by")],
        "deliveries": [_delivery(d) for d in WebhookDelivery.objects.filter(company=company)
                       .select_related("subscription")[:LAST_DELIVERIES]],
    })


# --- ключі API ----------------------------------------------------------------------------------

@api_view(["POST"])
def create_key(request):
    company = _admin_company(request.user)
    name = " ".join(str(request.data.get("name") or "").split())[:100]
    if len(name) < 2:
        raise ValidationError({"name": "Назвіть ключ, напр. «BAS Бухгалтерія»: так ви впізнаєте його в списку."})
    if company.api_keys.filter(revoked_at__isnull=True).count() >= MAX_KEYS:
        raise ValidationError({"detail": f"Діючих ключів не може бути більше {MAX_KEYS}: відкличте непотрібні."})
    with transaction.atomic():
        key, raw = ApiKey.issue(company, name, request.user)
        log(request.user, "api_key_created", key, f"Створено ключ API «{name}» ({key.key_prefix}…), лише читання",
            company=company)
    return Response({"key": _key(key), "secret": raw}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
def revoke_key(request, pk):
    company = _admin_company(request.user)
    key = get_object_or_404(company.api_keys, pk=pk)
    if key.revoked_at is None:
        with transaction.atomic():
            key.revoked_at, key.revoked_by = timezone.now(), request.user
            key.save(update_fields=["revoked_at", "revoked_by"])
            log(request.user, "api_key_revoked", key, f"Відкликано ключ API «{key.name}» ({key.key_prefix}…)",
                company=company)
    return Response(_key(key))


# --- підписки на події --------------------------------------------------------------------------

def _clean_url(value) -> str:
    url = str(value or "").strip()
    if len(url) > 500:
        raise ValidationError({"url": "Адреса задовга (до 500 символів)."})
    try:
        webhooks.check_url(url, resolve=False)
    except webhooks.UnsafeUrl as e:
        raise ValidationError({"url": str(e)}) from e
    return url


def _clean_events(value) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValidationError({"events": "Виберіть хоча б одну подію."})
    unknown = [e for e in value if e not in Event.values]
    if unknown:
        raise ValidationError({"events": f"Невідомі події: {', '.join(map(str, unknown))}."})
    return [e for e in Event.values if e in value]  # без повторів, у порядку довідника


@api_view(["POST"])
def create_webhook(request):
    company = _admin_company(request.user)
    url, events = _clean_url(request.data.get("url")), _clean_events(request.data.get("events"))
    if company.webhooks.count() >= MAX_WEBHOOKS:
        raise ValidationError({"detail": f"Підписок не може бути більше {MAX_WEBHOOKS}."})
    sub = WebhookSubscription(company=company, url=url, events=events,
                              is_active=bool(request.data.get("is_active", True)), created_by=request.user)
    secret = sub.set_new_secret()
    with transaction.atomic():
        sub.save()
        log(request.user, "webhook_created", sub, f"Підписка на події: {url} ({', '.join(events)})", company=company)
    return Response({"webhook": _webhook(sub), "secret": secret}, status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
def webhook(request, pk):
    company = _admin_company(request.user)
    sub = get_object_or_404(company.webhooks, pk=pk)
    if request.method == "DELETE":
        with transaction.atomic():
            log(request.user, "webhook_deleted", sub, f"Видалено підписку на події: {sub.url}", company=company)
            sub.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    changes = []
    if "url" in request.data:
        sub.url = _clean_url(request.data["url"])
        changes.append(f"адреса {sub.url}")
    if "events" in request.data:
        sub.events = _clean_events(request.data["events"])
        changes.append(f"події {', '.join(sub.events)}")
    if "is_active" in request.data:
        sub.is_active = bool(request.data["is_active"])
        changes.append("увімкнено" if sub.is_active else "вимкнено")
    if changes:
        with transaction.atomic():
            sub.save()
            log(request.user, "webhook_changed", sub, f"Підписку змінено: {'; '.join(changes)}", company=company)
    return Response(_webhook(sub))


@api_view(["POST"])
def webhook_secret(request, pk):
    """Новий секрет підпису (старий перестає діяти одразу). Показується один раз."""
    company = _admin_company(request.user)
    sub = get_object_or_404(company.webhooks, pk=pk)
    secret = sub.set_new_secret()
    with transaction.atomic():
        sub.save(update_fields=["secret_encrypted", "secret_hint", "updated_at"])
        log(request.user, "webhook_secret", sub, f"Новий секрет підпису для {sub.url}", company=company)
    return Response({"webhook": _webhook(sub), "secret": secret})


# --- зовнішні коди --------------------------------------------------------------------------------

def visible_objects(user, object_type: str):
    """Записи, які компанія користувача може зіставити зі своїми кодами (ті самі правила, що в кабінеті)."""
    ids = access.company_ids(user)
    if object_type == ObjectType.ORDER:
        return access.orders(user)
    if object_type in (ObjectType.TRIP, ObjectType.ACT):
        return access.trips(user)
    if object_type == ObjectType.INVOICE:
        return Invoice.objects.filter(Q(issuer_id__in=ids) | Q(payer_id__in=ids))
    if object_type == ObjectType.COMPANY:
        from api.counterparty_views import _links

        from companies.models import Company

        return Company.objects.filter(Q(id__in=list(_links(user)[0])) | Q(id__in=ids))
    if object_type == ObjectType.POINT:
        used = access.orders(user)
        return Point.objects.filter(Q(pk__in=access.points(user).values("pk"))
                                    | Q(pk__in=used.values("loading_point")) | Q(pk__in=used.values("unloading_point")))
    if object_type == ObjectType.TRACTOR:
        return access.tractors(user)
    if object_type == ObjectType.TRAILER:
        return access.trailers(user)
    if object_type == ObjectType.DRIVER:
        return access.drivers(user)
    raise ValidationError({"object_type": "Невідомий тип запису."})


def _ref(r: ExternalRef) -> dict:
    return {"id": r.id, "system": r.system, "system_display": r.get_system_display(),
            "object_type": r.object_type, "object_type_display": r.get_object_type_display(),
            "object_id": r.object_id, "external_code": r.external_code, "created_at": r.created_at}


@api_view(["GET", "POST"])
def external_refs(request):
    company = _company(request.user)
    if request.method == "GET":
        qs = company.external_refs.all()
        for name in ("system", "object_type", "object_id"):
            value = request.query_params.get(name)
            if value:
                qs = qs.filter(**{name: value})
        return Response({"systems": _choices(System), "object_types": _choices(ObjectType),
                         "can_edit": access.can(request.user, perm.MONEY),
                         "refs": [_ref(r) for r in qs[:500]]})
    if not access.can(request.user, perm.MONEY):
        raise PermissionDenied(REFS_DENIED)
    system, object_type = request.data.get("system"), request.data.get("object_type")
    code = " ".join(str(request.data.get("external_code") or "").split())[:100]
    if system not in System.values:
        raise ValidationError({"system": "Виберіть облікову систему."})
    if object_type not in ObjectType.values:
        raise ValidationError({"object_type": "Виберіть тип запису."})
    if not code:
        raise ValidationError({"external_code": "Вкажіть код запису у вашій обліковій системі."})
    try:
        object_id = int(request.data.get("object_id"))
    except (TypeError, ValueError) as e:
        raise ValidationError({"object_id": "Вкажіть id запису на платформі."}) from e
    if not visible_objects(request.user, object_type).filter(pk=object_id).exists():
        raise ValidationError({"object_id": "Такого запису немає або він не стосується вашої компанії."})
    try:
        with transaction.atomic():
            ref = ExternalRef.objects.create(company=company, system=system, object_type=object_type,
                                             object_id=object_id, external_code=code, created_by=request.user)
    except IntegrityError as e:
        raise ValidationError({"detail": "Для цього запису код у цій системі вже є, або цей код уже "
                                         "прив'язано до іншого запису."}) from e
    return Response(_ref(ref), status=status.HTTP_201_CREATED)


@api_view(["DELETE"])
def external_ref(request, pk):
    company = _company(request.user)
    ref = get_object_or_404(company.external_refs, pk=pk)
    if not access.can(request.user, perm.MONEY):
        raise PermissionDenied(REFS_DENIED)
    ref.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)
