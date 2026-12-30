"""Посилання на замовлення для знайомих перевізників (рішення 30.12.2026).

Замовник у картці свого замовлення бере звичайне посилання («Скопіювати посилання») або видає особисте —
з готовою ставкою й кількістю рейсів — і надсилає його у Viber, Telegram чи e-mail. Замовлення однаково
видно всім на карті й у «Доступних замовленнях»: посилання — лише швидкий шлях до нього.

Сторінка за посиланням (`/o/<код>` у кабінетах) бере дані з `share/<код>/` без входу: маршрут, дати,
вантаж, обсяг, кузов, ставка й назва замовника — без телефонів, приміток для водіїв і внутрішніх даних.
Якщо людина вже увійшла, у відповіді є блок `viewer`: що саме вона може зробити (запропонувати, погодитися)
або чому ні. Погодитися (`share/<код>/accept/`) — лише за особистим посиланням і лише акредитованому
перевізнику, як і подати пропозицію.

Невдалі спроби з недійсним посиланням рахуємо за IP (accounts/throttle.py): після межі — 429.
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts import throttle
from audit.services import log
from companies import roles as perm
from companies.models import Company
from market import share_services as share
from market.models import OrderShareLink
from notifications import events as notify
from orders.models import Allocation, Offer, Order, num
from points.models import distance_m

from . import access
from .actions import _own_order, market_orders, validation_errors, with_free_trips

L = OrderShareLink

NOT_FOUND = ("Посилання не діє: в адресі помилка або замовник перевипустив посилання. "
             "Попросіть у замовника нове.")


# --- Замовник: блок «Поділитися» в картці замовлення ------------------------------------------------

def _link_row(link: OrderShareLink, money: bool) -> dict:
    return {
        "id": link.id,
        "kind": link.kind,
        "status": link.status,
        "status_display": link.status_display,
        "rate": link.rate if money else None,
        "trips": link.trips,
        "company_code": link.company_code,
        "expires_at": link.expires_at,
        "created_at": link.created_at,
        "created_by": str(link.created_by) if link.created_by else "",
        "accepted_at": link.accepted_at,
        "accepted_company": str(link.accepted_company) if link.accepted_company else "",
        "contract_id": link.allocation_id,
        "revoked_at": link.revoked_at,
    }


def _state(order: Order, user) -> dict:
    money = access.sees_money(user)
    current = share.open_link(order)
    personal = order.share_links.filter(kind=L.Kind.PERSONAL).select_related(
        "created_by", "accepted_company")
    published = order.status == Order.Status.PUBLISHED
    return {
        "can_issue": published and access.can(user, perm.ORDERS),
        "can_issue_personal": published and access.can(user, perm.DECIDE),
        "free_trips": order.free_trips,
        "rate_unit": order.rate_unit,
        "rate_suffix": order.rate_suffix,
        "budget_rate": order.budget_rate if money else None,
        "max_days": L.MAX_DAYS,
        "default_days": L.DEFAULT_DAYS,
        # Звичайне посилання замовник може скопіювати будь-коли (див. OrderShareLink)
        "open": {"path": current.path, "created_at": current.created_at} if current else None,
        "personal": [_link_row(x, money) for x in personal],
    }


@api_view(["GET", "POST"])
@validation_errors
def order_share_links(request, pk):
    """GET — стан блоку «Поділитися»; POST {kind: "open", reissue?} — звичайне посилання (наявне чи нове);
    POST {kind: "personal", rate, trips, company_code?, days?} — особисте, повна адреса лише в цій відповіді."""
    order = _own_order(request, pk)
    if request.method == "GET":
        return Response(_state(order, request.user))
    access.require_writable(request.user)
    access.require_accreditation(order.customer)
    data = request.data
    kind = data.get("kind")
    if kind == L.Kind.OPEN:
        with transaction.atomic():
            reissue = bool(data.get("reissue"))
            link, created = share.issue_open(order, request.user, reissue=reissue)
            if created:
                log(request.user, "order_share_issued", link,
                    f"{'Перевипущено' if reissue else 'Видано'} звичайне посилання на замовлення №{order.number}.",
                    company=order.customer)
        return Response({**_state(order, request.user), "issued_path": link.path},
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
    if kind == L.Kind.PERSONAL:
        access.require(request.user, perm.DECIDE)  # ставка в посиланні — це вже рішення про ціну
        with transaction.atomic():
            link, token = share.issue_personal(order, request.user, data.get("rate"), data.get("trips"),
                                               data.get("company_code"), data.get("days"))
            whom = f" для компанії з кодом {link.company_code}" if link.company_code else ""
            log(request.user, "order_share_issued", link,
                f"Видано особисте посилання на замовлення №{order.number}{whom}: {link.trips} рейс(ів) за ставкою "
                f"{num(link.rate)} {order.rate_suffix}, діє до {link.expires_at:%d.%m.%Y %H:%M}.",
                company=order.customer)
        return Response({**_state(order, request.user), "issued_path": f"/o/{token}", "issued_id": link.id},
                        status=status.HTTP_201_CREATED)
    return Response({"detail": "Невідомий вид посилання."}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@validation_errors
def revoke_share_link(request, pk):
    """Замовник відкликає посилання свого замовлення (особисте чи звичайне)."""
    link = get_object_or_404(L.objects.select_related("order"), pk=pk)
    order = _own_order(request, link.order_id)
    access.require_writable(request.user)
    if link.kind == L.Kind.PERSONAL:
        access.require(request.user, perm.DECIDE)
    with transaction.atomic():
        was_active = link.status == "active"
        link = share.revoke(link, request.user)
        if was_active:
            log(request.user, "order_share_revoked", link,
                f"Відкликано {link.get_kind_display()} посилання на замовлення №{order.number}.",
                company=order.customer)
    return Response(_state(order, request.user))


# --- Сторінка за посиланням (без входу) --------------------------------------------------------------

def _find(request, token: str) -> OrderShareLink:
    ip = throttle.by_ip(request)
    throttle.ensure_allowed((throttle.ORDER_SHARE_IP, ip))
    link = L.find(token)
    if link is None:
        throttle.ORDER_SHARE_IP.fail(ip)
        raise NotFound(NOT_FOUND)
    return link


def _point(p) -> dict:
    """Точка без приміток для водіїв, контактів і точної адреси: назва, тип і населений пункт."""
    return {
        "name": p.name,
        "kind_display": p.get_kind_display(),
        "settlement": p.settlement.full_label if p.settlement_id else "",
    }


def _public(link: OrderShareLink) -> dict:
    o = link.order
    lp, up = o.loading_point, o.unloading_point
    personal = link.kind == L.Kind.PERSONAL
    return {
        "kind": link.kind,
        "order": {
            "number": o.number,
            "cargo_name": o.cargo_name,
            "cargo_type": str(o.cargo_type),
            "packaging": o.packaging,
            "total_t": o.total_t,
            "trip_t": o.trip_t,
            "planned_trips": o.planned_trips,
            "free_trips": o.free_trips,
            "body_display": o.get_body_display(),
            "temperature": o.temperature,
            "date_from": o.date_from,
            "date_to": o.date_to,
            "rate_unit": o.rate_unit,
            "rate_unit_display": o.get_rate_unit_display(),
            "budget_rate": None if personal else o.budget_rate,
            "loading": _point(lp),
            "unloading": _point(up),
            "distance_km": o.distance_km,
            "straight_km": round(distance_m(lp.lat, lp.lng, up.lat, up.lng) / 1000, 1),
            "loading_free_hours": o.loading_free_hours,
            "loading_idle_rate": o.loading_idle_rate,
            "unloading_free_hours": o.unloading_free_hours,
            "unloading_idle_rate": o.unloading_idle_rate,
            "idle_run_percent": o.idle_run_percent,
            "customer": str(o.customer),
            "customer_accreditation": o.customer.get_accreditation_display(),
        },
        # Умови особистого посилання; компанію показуємо кодом, який вказав замовник
        "offer": {
            "rate": link.rate,
            "trips": link.trips,
            "volume_t": link.trips * o.trip_t,
            "company_code": link.company_code,
            "expires_at": link.expires_at,
        } if personal else None,
    }


def _carrier(user) -> Company | None:
    return access.companies(user).filter(is_carrier=True).order_by("name").first()


def _viewer(link: OrderShareLink, user) -> dict | None:
    """Що може зробити той, хто ввійшов. None — гість (сторінка пропонує увійти чи зареєструватися)."""
    if not user.is_authenticated:
        return None
    order = link.order
    ids = access.company_ids(user)
    carrier = _carrier(user)
    allocation = (Allocation.objects.filter(order=order, carrier_id__in=ids).values_list("pk", flat=True).first()
                  if ids else None)
    my_offer = (Offer.objects.filter(order=order, carrier_id__in=ids).order_by("-created_at").first()
                if ids else None)
    in_market = carrier is not None and with_free_trips(market_orders(user)).filter(pk=order.pk).exists()
    reason = None
    if not ids:
        reason = "Ви не працюєте в жодній компанії на платформі."
    elif order.customer_id in ids:
        reason = "Це замовлення вашої компанії."
    elif carrier is None:
        reason = "Пропонувати й погоджуватися може лише компанія-перевізник."
    elif carrier.blocked_at is not None:
        reason = access.blocked_text(carrier)
    elif carrier.accreditation == Company.Accreditation.NONE:
        reason = ("Пропонувати можна після акредитації компанії: завантажте документи в розділі «Компанія» "
                  "й дочекайтеся перевірки оператора. Посилання збережіть — воно знадобиться.")
    elif link.kind == L.Kind.PERSONAL:
        reason = share.accept_blocker(link, carrier) or (
            None if access.can(user, perm.DECIDE) else perm.DENIED[perm.DECIDE])
    else:
        reason = share.link_closed_reason(link)
        if reason is None and not in_market:
            reason = (f"Замовлення не з'являється у ваших «Доступних замовленнях»: потрібен власний причіп типу "
                      f"«{order.get_body_display()}» і вільні рейси.")
        elif reason is None and not access.can(user, perm.OFFERS):
            reason = perm.DENIED[perm.OFFERS]
    personal = link.kind == L.Kind.PERSONAL
    return {
        "logged_in": True,
        "has_company": bool(ids),
        "order_id": order.pk if (order.customer_id in ids or allocation or in_market) else None,
        "own_order": order.customer_id in ids,
        "is_carrier": carrier is not None,
        "in_market": in_market,
        "can_offer": not personal and reason is None,
        "can_accept": personal and reason is None,
        "reason": reason,
        "allocation_id": allocation,
        "accepted_by_me": personal and link.accepted_company_id is not None and link.accepted_company_id in ids,
        "my_offer": {"status": my_offer.status, "status_display": my_offer.get_status_display(),
                     "trips": my_offer.trips} if my_offer else None,
    }


@never_cache
@api_view(["GET"])
@permission_classes([AllowAny])
def share_page(request, token):
    """Дані сторінки за посиланням. Посилання, що більше не діє, — 410 з поясненням (дані замовлення не
    віддаємо). Виняток — перевізник, який сам погодився: він бачить замовлення й посилання на договір."""
    link = _find(request, token)
    viewer = _viewer(link, request.user)
    closed = share.link_closed_reason(link)
    if closed and not (viewer and viewer["accepted_by_me"]):
        response = Response({"detail": closed, "closed": True}, status=status.HTTP_410_GONE)
    else:
        response = Response({**_public(link), "closed": closed, "viewer": viewer})
    response["X-Robots-Tag"] = "noindex"
    return response


@api_view(["POST"])
@validation_errors
def share_accept(request, token):
    """«Погоджуюсь» за особистим посиланням: прийнята пропозиція й договір-заявка на підпис."""
    link = _find(request, token)
    access.require_writable(request.user)
    carrier = _carrier(request.user)
    if carrier is None:
        raise PermissionDenied("Погодитися може лише компанія-перевізник.")
    access.require_accreditation(carrier)
    access.require(request.user, perm.DECIDE)
    order = link.order
    with transaction.atomic():
        link, allocation, offer, rejected_ids = share.accept(link, carrier, request.user)
        log(request.user, "order_share_accepted", link,
            f"{carrier} погодився за особистим посиланням на замовлення №{order.number}: {allocation.trips} рейс(ів) "
            f"за ставкою {num(allocation.rate)} {order.rate_suffix}. Договір-заявка {allocation.contract_number}.",
            company=carrier)
        rejected = Offer.objects.filter(pk__in=rejected_ids).select_related("carrier")
        notify.offers_decided(offer, allocation, rejected, request.user)
        notify.share_link_accepted(link, allocation, request.user)
    return Response({"ok": True, "allocation": allocation.id, "order": order.pk,
                     "contract_path": f"/cabinet/orders/{order.pk}/contract/{allocation.pk}"})
