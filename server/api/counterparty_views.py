"""С-5 «Контрагенти»: компанії, з якими моя компанія вже працювала або працює.

Контрагент — компанія, з якою ми зустрілися в одному замовленні, пропозиції, договорі чи рейсі
в будь-якій ролі. Хто кого бачить, повторює правила `access.py`:

- замовник бачить відправника, одержувача, перевізників із частинами замовлення
  і перевізників, що подали пропозицію;
- відправник і одержувач бачать замовника, одне одного й перевізників із частинами;
- перевізник бачить замовника, відправника й одержувача тих замовлень, де має частину;
  якщо лише подав пропозицію — тільки замовника. Інші перевізники того самого замовлення
  йому не контрагенти (це конкуренти).

Чернетки не рахуються: їх бачить лише замовник. Чужа компанія без спільних угод для
користувача не існує — і в списку, і за прямим посиланням (404).

Партнерові показуємо лише реквізити, потрібні для роботи: назву, код, адресу, телефон,
рівень акредитації. IBAN, банк, e-mail, ПДВ і внутрішні дані — ні.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Q
from django.http import Http404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from companies.models import Company
from orders.models import Allocation, Offer, Order
from trips.models import Trip, carrier_rating

from . import access, bulk, filters
from .pagination import paginated
from .review_views import can_see_carrier_reviews

CUSTOMER, CARRIER, SHIPPER, CONSIGNEE = access.CUSTOMER, access.CARRIER, access.SHIPPER, access.CONSIGNEE
SITE_SIDE = {CUSTOMER, SHIPPER, CONSIGNEE}
ROLE_ORDER = [CUSTOMER, CARRIER, SHIPPER, CONSIGNEE]
ROLE_LABEL = {CUSTOMER: "замовник", CARRIER: "перевізник", SHIPPER: "вантажовідправник",
              CONSIGNEE: "вантажоодержувач"}


@dataclass
class Link:
    """Що спільного з однією компанією."""

    roles: set = field(default_factory=set)       # ким вона була щодо мене
    orders: set = field(default_factory=set)      # id замовлень
    trips: set = field(default_factory=set)       # id рейсів
    last_trip: object = None                      # дата останнього рейсу


def _links(user) -> tuple[dict[int, Link], dict, dict]:
    """Усі контрагенти користувача: {id компанії: Link}, а також дані замовлень і рейсів для картки."""
    ids = access.company_ids(user)
    links: dict[int, Link] = defaultdict(Link)
    if not ids:
        return {}, {}, {}

    def add(company_id, role, order_id=None):
        if company_id is None or company_id in ids:
            return
        link = links[company_id]
        link.roles.add(role)
        if order_id is not None:
            link.orders.add(order_id)

    # Замовлення: ті, що видно через access.orders, плюс ті, куди моя компанія подала пропозицію.
    order_qs = (
        Order.objects.filter(Q(id__in=access.orders(user).values("id")) | Q(offers__carrier_id__in=ids))
        .exclude(status=Order.Status.DRAFT).distinct()
    )
    orders = {o["id"]: o for o in order_qs.values(
        "id", "number", "cargo_name", "status", "total_t", "date_from", "date_to",
        "customer_id", "shipper_id", "consignee_id",
    )}
    alloc_carriers = defaultdict(set)
    for order_id, carrier_id in Allocation.objects.filter(order_id__in=orders).values_list("order_id", "carrier_id"):
        alloc_carriers[order_id].add(carrier_id)
    offer_carriers = defaultdict(set)
    for order_id, carrier_id in Offer.objects.filter(order_id__in=orders).values_list("order_id", "carrier_id"):
        offer_carriers[order_id].add(carrier_id)

    for oid, o in orders.items():
        mine = {r for r, cid in ((CUSTOMER, o["customer_id"]), (SHIPPER, o["shipper_id"]),
                                 (CONSIGNEE, o["consignee_id"])) if cid in ids}
        has_part = bool(alloc_carriers[oid] & ids)
        if mine or has_part:
            # Сторони вантажу видно всім учасникам замовлення
            add(o["customer_id"], CUSTOMER, oid)
            add(o["shipper_id"], SHIPPER, oid)
            add(o["consignee_id"], CONSIGNEE, oid)
        elif offer_carriers[oid] & ids:
            add(o["customer_id"], CUSTOMER, oid)  # лише пропозиція: контрагент — замовник
        if mine:
            for carrier_id in alloc_carriers[oid]:
                add(carrier_id, CARRIER, oid)
        if CUSTOMER in mine:
            for carrier_id in offer_carriers[oid]:
                add(carrier_id, CARRIER, oid)

    # Рейси — лише видимі через access.trips; скасовані не рахуємо.
    trips = {t["id"]: t for t in access.trips(user).exclude(status=Trip.Status.CANCELLED).values(
        "id", "ttn_number", "date", "status", "allocation__carrier_id", "allocation__order_id",
        "allocation__order__customer_id", "allocation__order__shipper_id", "allocation__order__consignee_id",
    )}
    for tid, t in trips.items():
        sides = {t["allocation__order__customer_id"], t["allocation__order__shipper_id"],
                 t["allocation__order__consignee_id"]}
        partners = set(sides)
        if sides & ids:  # я — сторона вантажу: бачу й перевізника рейсу
            partners.add(t["allocation__carrier_id"])
        for company_id in partners - ids:
            link = links.get(company_id)
            if link is None:  # без ролі в замовленні сюди не потрапляє, але про всяк випадок
                continue
            link.trips.add(tid)
            if link.last_trip is None or t["date"] > link.last_trip:
                link.last_trip = t["date"]
    return dict(links), orders, trips


def _roles(link: Link) -> list[dict]:
    return [{"code": r, "label": ROLE_LABEL[r]} for r in ROLE_ORDER if r in link.roles]


def _brief(company: Company, link: Link, rating=None) -> dict:
    return {
        "id": company.id,
        "title": str(company),
        "code": company.code,
        "phone": company.phone,
        "accreditation": company.accreditation,
        "accreditation_display": company.get_accreditation_display(),
        "roles": _roles(link),
        "orders_count": len(link.orders),
        "trips_count": len(link.trips),
        "last_trip": link.last_trip,
        "rating": (rating or carrier_rating(company.id)) if company.is_carrier else None,
    }


@api_view(["GET"])
def counterparties(request):
    """Список контрагентів моєї компанії.

    ?role=customer|carrier|shipper|consignee — ким компанія була щодо нас; ?q= — назва, код, телефон.
    Без ?limit= — масив (як раніше); з ?limit=&offset= — сторінка з count і role_counts (для вкладок).
    """
    links, _, _ = _links(request.user)
    params = request.query_params
    base = Company.objects.filter(id__in=links)
    for w in filters.words(params):
        base = base.filter(Q(name__icontains=w) | Q(code__icontains=w) | Q(phone__icontains=w))
    role = filters.role(params)
    qs = base.filter(id__in=[i for i, link in links.items() if role in link.roles]) if role else base
    qs = qs.order_by("name", "id")

    def serialize(rows):
        rated = bulk.ratings(c.id for c in rows if c.is_carrier)
        return [_brief(c, links[c.id], rated.get(c.id)) for c in rows]

    def role_counts():
        ids = set(base.values_list("id", flat=True))
        return {"all": len(ids), **{r: sum(1 for i in ids if r in links[i].roles) for r in ROLE_ORDER}}

    return paginated(request, qs, serialize, role_counts=role_counts)


@api_view(["GET"])
def counterparty(request, pk):
    """Картка контрагента: реквізити для партнера, спільні замовлення й рейси."""
    links, orders, trips = _links(request.user)
    link = links.get(pk)
    if link is None:
        raise Http404
    company = Company.objects.get(pk=pk)
    visible_orders = set(access.orders(request.user).filter(id__in=link.orders).values_list("id", flat=True))
    status_label = dict(Order.Status.choices)
    trip_label = dict(Trip.Status.choices)
    return Response({
        **_brief(company, link),
        "legal_address": company.legal_address,
        "platform_roles": company.roles,
        # Відгуки про перевізника — за правилами відгуків (замовнику, якому він подавав пропозицію чи віз)
        "reviews_visible": company.is_carrier and can_see_carrier_reviews(request.user, company),
        "orders": [
            {
                "id": o["id"], "number": o["number"], "cargo_name": o["cargo_name"], "total_t": o["total_t"],
                "date_from": o["date_from"], "date_to": o["date_to"],
                "status": o["status"], "status_display": status_label.get(o["status"], o["status"]),
                # Лише пропозиція без частини: картки замовлення в кабінеті немає
                "can_open": o["id"] in visible_orders,
            }
            for o in sorted((orders[i] for i in link.orders), key=lambda o: -o["number"])
        ],
        "trips": [
            {
                "id": t["id"], "ttn_number": t["ttn_number"], "date": t["date"], "status": t["status"],
                "status_display": trip_label.get(t["status"], t["status"]),
                "order_number": orders[t["allocation__order_id"]]["number"]
                if t["allocation__order_id"] in orders else None,
            }
            for t in sorted((trips[i] for i in link.trips), key=lambda t: (t["date"], t["ttn_number"]), reverse=True)
        ],
    })
