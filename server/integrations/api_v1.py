"""``/api/v1/…`` — дані компанії для її облікової системи (BAS/1С, M.E.Doc, Odoo, власна ERP).

Вхід — ключем API компанії (integrations/auth.py), лише читання. Компанія ключа бачить рівно те, що
бачать її працівники в кабінеті: вибірки — через ``api/access.py``.

Поступове забирання: кожен запис має ``changed_at``. Облікова система запам'ятовує курсор ``next``
з відповіді (``updated_since`` + ``after_id``) і наступного разу питає лише змінене після нього.
Суми й вага — рядками («24.78»), щоб не втрачати копійки й кілограми на перетворенні в число з комою.
Формат описано в docs/integrations.md, розділ «Облікові системи». Версія — в адресі: зміни, що ламають
формат, підуть у /api/v2/, а v1 житиме далі.
"""

import datetime
from decimal import Decimal

from django.db.models import F, Max, Q
from django.db.models.functions import Coalesce, Greatest
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from api import access
from billing.invoices import document as invoice_document
from billing.models import Invoice
from companies.models import Company
from orders.models import Order
from trips.models import Trip

from .auth import ApiKeyAuthentication, ApiKeyReadOnly
from .models import ExternalRef, ObjectType

DEFAULT_LIMIT = 100
MAX_LIMIT = 500


def plain(value):
    """Decimal → рядок, дати → ISO; рекурсивно для словників і списків."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    return value


def v1_view(fn):
    """GET-кінцева точка для облікових систем: лише ключ API, лише читання."""
    return api_view(["GET"])(authentication_classes([ApiKeyAuthentication])(
        permission_classes([ApiKeyReadOnly])(fn)))


# --- курсор «змінено після» ------------------------------------------------------------------

def _since(request):
    raw = (request.query_params.get("updated_since") or "").strip()
    if not raw:
        return None
    value = parse_datetime(raw.replace(" ", "+"))  # «+02:00» у адресі без кодування стає пробілом
    if value is None:
        day = parse_date(raw)
        if day is None:
            raise ValidationError({"updated_since": "Формат: 2026-12-30T10:00:00+02:00 або 2026-12-30."})
        value = datetime.datetime.combine(day, datetime.time.min)
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value


def _int_param(request, name: str, default: int | None, lo: int = 0, hi: int | None = None):
    raw = request.query_params.get(name)
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise ValidationError({name: "Має бути ціле число."}) from e
    return max(lo, min(value, hi)) if hi is not None else max(lo, value)


def _page(request, qs, object_type: str, serialize):
    """Сторінка за курсором (changed_at, id) і зовнішні коди компанії для її рядків."""
    since = _since(request)
    after_id = _int_param(request, "after_id", None)
    limit = _int_param(request, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    if since is not None and after_id is None:  # лише час — строго після нього
        qs = qs.filter(changed_at__gt=since)
    elif since is not None:  # курсор next: той самий час, але id більший
        qs = qs.filter(Q(changed_at__gt=since) | Q(changed_at=since, pk__gt=after_id))
    rows = list(qs.order_by("changed_at", "pk")[:limit + 1])
    more = len(rows) > limit
    rows = rows[:limit]
    company_id = request.auth.company_id
    refs: dict[int, dict] = {}
    for r in ExternalRef.objects.filter(company_id=company_id, object_type=object_type,
                                        object_id__in=[o.pk for o in rows]):
        refs.setdefault(r.object_id, {})[r.system] = r.external_code
    results = []
    for o in rows:
        item = serialize(o)
        item["changed_at"] = o.changed_at
        item["external_refs"] = refs.get(o.pk, {})
        results.append(plain(item))
    last = rows[-1] if rows else None
    return Response({
        "results": results,
        "has_more": more,
        "next": {"updated_since": last.changed_at.isoformat(), "after_id": last.pk} if last else None,
    })


# --- однакові шматки записів -------------------------------------------------------------------

def company_brief(c: Company | None) -> dict | None:
    if c is None:
        return None
    return {"id": c.id, "name": str(c), "code": c.code}


def point_brief(p) -> dict:
    return {"id": p.id, "name": p.name, "address": p.address}


def order_data(o: Order, principal) -> dict:
    sees_budget = access.sees_money(principal) and o.customer_id in access.company_ids(principal)
    return {
        "id": o.id, "number": o.number, "status": o.status, "status_display": o.get_status_display(),
        "customer": company_brief(o.customer), "shipper": company_brief(o.shipper),
        "consignee": company_brief(o.consignee),
        "loading_point": point_brief(o.loading_point), "unloading_point": point_brief(o.unloading_point),
        "cargo_name": o.cargo_name, "cargo_type": str(o.cargo_type), "packaging": o.packaging,
        "total_t": o.total_t, "trip_t": o.trip_t, "date_from": o.date_from, "date_to": o.date_to,
        "rate_unit": o.rate_unit,
        "budget_rate": o.budget_rate if sees_budget else None,
        "created_at": o.created_at, "closed_at": o.closed_at,
    }


def trip_data(t: Trip, principal) -> dict:
    o, a = t.allocation.order, t.allocation
    freight = None
    if principal is not None and access.sees_freight_price(principal, o, a):
        freight = {"rate_unit": o.rate_unit, "rate": a.rate}
    return {
        "id": t.id, "ttn_number": t.ttn_number, "seq": t.seq, "date": t.date,
        "status": t.status, "status_display": t.get_status_display(),
        "order": {"id": o.id, "number": o.number}, "contract_number": a.contract_number,
        "customer": company_brief(o.customer), "carrier": company_brief(a.carrier),
        "shipper": company_brief(o.shipper), "consignee": company_brief(t.cur_consignee),
        "loading_point": point_brief(t.cur_loading_point), "unloading_point": point_brief(t.cur_unloading_point),
        "cargo_name": o.cargo_name,
        "planned_t": t.planned_t, "loaded_t": t.loaded_t, "unloaded_t": t.unloaded_t,
        "loading_ticket": t.loading_ticket, "unloading_ticket": t.unloading_ticket,
        "tractor_plate": t.tractor.plate, "trailer_plate": t.trailer.plate if t.trailer_id else "",
        "driver_name": t.driver.full_name if t.driver_id else "",
        "arrived_loading_at": t.arrived_loading_at, "departed_loading_at": t.departed_loading_at,
        "arrived_unloading_at": t.arrived_unloading_at, "delivered_at": t.delivered_at,
        "signed_shipper_at": t.signed_shipper_at, "signed_driver_at": t.signed_driver_at,
        "signed_consignee_at": t.signed_consignee_at,
        "freight": freight,
    }


def act_data(t: Trip) -> dict:
    """Акт приймання: одержувач підписав ТТН і акт після вивантаження."""
    o = t.allocation.order
    return {
        "id": t.id, "trip_id": t.id, "ttn_number": t.ttn_number, "order": {"id": o.id, "number": o.number},
        "contract_number": t.allocation.contract_number,
        "customer": company_brief(o.customer), "carrier": company_brief(t.allocation.carrier),
        "consignee": company_brief(t.cur_consignee), "cargo_name": o.cargo_name,
        "loaded_t": t.loaded_t, "unloaded_t": t.unloaded_t, "delivered_at": t.delivered_at,
        "signed_at": t.signed_consignee_at, "damage_note": t.damage_note,
    }


TRIP_RELATED = ["allocation__order__customer", "allocation__order__shipper", "allocation__order__consignee",
                "allocation__order__loading_point", "allocation__order__unloading_point", "allocation__carrier",
                "tractor", "trailer", "driver", "consignee_override", "loading_point_override",
                "unloading_point_override"]


# --- кінцеві точки ----------------------------------------------------------------------------

@v1_view
def index(request):
    key = request.auth
    return Response({
        "version": "v1",
        "company": company_brief(key.company),
        "key": {"name": key.name, "scope": key.scope},
        "endpoints": ["orders/", "trips/", "invoices/", "acts/", "counterparties/", "external-refs/"],
        "docs": "docs/integrations.md, розділ «Облікові системи»",
    })


@v1_view
def orders(request):
    p = request.user
    qs = (Order.objects.filter(pk__in=access.orders(p).values("pk"))
          .select_related("customer", "shipper", "consignee", "loading_point", "unloading_point", "cargo_type")
          .annotate(changed_at=F("updated_at")))
    return _page(request, qs, ObjectType.ORDER, lambda o: order_data(o, p))


def _trip_changed_at():
    """Рейс не має поля «змінено»: беремо найпізніше з часу створення, подій журналу (кроки, вага,
    переадресація, підписи) і підписів е-ТТН."""
    created = F("created_at")
    return Greatest(
        created,
        Coalesce(Max(Coalesce("events__received_at", "events__at")), created),
        Coalesce("signed_shipper_at", created), Coalesce("signed_driver_at", created),
        Coalesce("signed_consignee_at", created),
    )


@v1_view
def trips(request):
    p = request.user
    qs = (Trip.objects.filter(pk__in=access.trips(p).values("pk")).select_related(*TRIP_RELATED)
          .annotate(changed_at=_trip_changed_at()))
    return _page(request, qs, ObjectType.TRIP, lambda t: trip_data(t, p))


@v1_view
def invoices(request):
    ids = access.company_ids(request.user)
    qs = (Invoice.objects.filter(Q(issuer_id__in=ids) | Q(payer_id__in=ids))
          .select_related("trip__allocation__order", "issuer", "payer").annotate(changed_at=F("created_at")))
    return _page(request, qs, ObjectType.INVOICE, invoice_document)


@v1_view
def acts(request):
    ids = access.company_ids(request.user)
    parties = (Q(allocation__order__customer_id__in=ids) | Q(allocation__carrier_id__in=ids)
               | Trip.consignee_q(ids))
    qs = (Trip.objects.filter(pk__in=access.trips(request.user).filter(parties).values("pk"),
                              signed_consignee_at__isnull=False)
          .select_related(*TRIP_RELATED).annotate(changed_at=F("signed_consignee_at")))
    return _page(request, qs, ObjectType.ACT, act_data)


@v1_view
def counterparties(request):
    """Компанії, з якими є договір-заявка чи рейс (як «Контрагенти» в кабінеті). Без IBAN і банку."""
    from api.counterparty_views import ROLE_LABEL, ROLE_ORDER, _links

    links, _, _ = _links(request.user)
    qs = Company.objects.filter(id__in=links).annotate(changed_at=F("updated_at"))

    def serialize(c: Company) -> dict:
        return {"id": c.id, "legal_form": c.legal_form, "name": c.name, "title": str(c), "code": c.code,
                "legal_address": c.legal_address, "phone": c.phone, "email": c.email,
                "roles": [{"code": r, "label": ROLE_LABEL[r]} for r in ROLE_ORDER if r in links[c.id].roles]}

    return _page(request, qs, ObjectType.COMPANY, serialize)


@v1_view
def external_refs(request):
    """Зовнішні коди компанії ключа (додаються в кабінеті; через API — згодом, з правом запису)."""
    qs = ExternalRef.objects.filter(company_id=request.auth.company_id).annotate(changed_at=F("created_at"))
    system = request.query_params.get("system")
    if system:
        qs = qs.filter(system=system)

    def serialize(r: ExternalRef) -> dict:
        return {"id": r.id, "system": r.system, "object_type": r.object_type, "object_id": r.object_id,
                "external_code": r.external_code, "created_at": r.created_at}

    return _page(request, qs, "external_ref", serialize)
