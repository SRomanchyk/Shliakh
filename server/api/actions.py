"""Дії угоди з кабінетів: замовлення → пропозиції → розподіл → договір-заявка → рейси.

Бізнес-правила живуть у моделях і services.py (їх же використовує адмінка). Тут — лише
перевірка, ХТО діє: кожна дія дозволена тільки відповідній стороні угоди.
"""

import functools

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from companies.models import Company
from fleet.models import Trailer
from orders import services as order_services
from orders.models import Allocation, CargoType, Offer, Order
from points.models import Point
from trips.models import Trip

from . import access, serializers as s


def validation_errors(view):
    """Помилки бізнес-правил → відповідь 400 з людським поясненням."""

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except ValidationError as e:
            if hasattr(e, "error_dict"):
                errors = {k: [str(m) for m in v] for k, v in e.message_dict.items()}
                first = next(iter(errors.values()))[0]
                return Response({"detail": first, "errors": errors}, status=status.HTTP_400_BAD_REQUEST)
            return Response({"detail": " ".join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)

    return wrapper


def acting_company(user, role: str, wanted=None) -> Company:
    """Компанія користувача з потрібною роллю. Якщо їх кілька — та, що передана в запиті."""
    qs = access.companies(user).filter(**{f"is_{role}": True})
    if wanted:
        qs = qs.filter(pk=wanted)
    company = qs.order_by("name").first()
    if company is None:
        raise PermissionDenied("Ця дія доступна лише компанії з відповідною роллю.")
    return company


# --- Довідники для форми замовлення ----------------------------------------------------------

@api_view(["GET"])
def catalog(request):
    """Вид вантажу, типи кузова, відправники й одержувачі з їхніми точками (З-2)."""

    def companies(role, use):
        points = Point.objects.filter(is_active=True, use__in=[use, Point.Use.BOTH]).order_by("name")
        result = []
        for c in Company.objects.filter(**{f"is_{role}": True}).order_by("name"):
            pts = [p for p in points if p.company_id == c.id]
            if pts:
                result.append({**s.CompanyBriefSerializer(c).data, "points": s.PointBriefSerializer(pts, many=True).data})
        return result

    return Response({
        "cargo_types": [
            {"id": c.id, "name": c.name, "needs_temperature": c.needs_temperature, "default_body": c.default_body}
            for c in CargoType.objects.order_by("name")
        ],
        "bodies": [{"value": v, "label": l} for v, l in Trailer.Body.choices],
        "rate_units": [{"value": v, "label": l} for v, l in Order.RateUnit.choices],
        "shippers": companies("shipper", Point.Use.LOADING),
        "consignees": companies("consignee", Point.Use.UNLOADING),
    })


# --- Замовник ------------------------------------------------------------------------------

ORDER_FIELDS = [
    "cargo_name", "cargo_price_per_t", "packaging", "accompanying_docs", "total_t", "trip_t", "body",
    "temperature", "date_from", "date_to", "rate_unit", "budget_rate", "distance_km", "notes",
]
ORDER_FKS = ["shipper", "consignee", "loading_point", "unloading_point", "cargo_type"]


@api_view(["POST"])
@validation_errors
def create_order(request):
    """З-2. Нове замовлення (чернетка). Створює лише замовник."""
    data = request.data
    customer = acting_company(request.user, "customer", data.get("customer"))
    order = Order(customer=customer, created_by=request.user)
    for f in ORDER_FIELDS:
        value = data.get(f)
        if value not in (None, ""):
            setattr(order, f, value)
    for f in ORDER_FKS:
        value = data.get(f)
        setattr(order, f"{f}_id", int(value) if str(value or "").isdigit() else None)
    order.full_clean()
    order.save()
    if data.get("publish"):
        order_services.publish(order)
    return Response(s.OrderDetailSerializer(order, context={"request": request}).data, status=status.HTTP_201_CREATED)


def _own_order(request, pk) -> Order:
    order = get_object_or_404(access.orders(request.user), pk=pk)
    if access.CUSTOMER not in access.roles_in_order(request.user, order):
        raise PermissionDenied("Це може зробити лише замовник.")
    return order


@api_view(["POST"])
@validation_errors
def publish_order(request, pk):
    order = _own_order(request, pk)
    order_services.publish(order)
    return Response({"ok": True})


@api_view(["POST"])
@validation_errors
def accept_offer(request, pk):
    """Замовник приймає пропозицію повністю або на частину рейсів."""
    offer = get_object_or_404(Offer.objects.select_related("order"), pk=pk)
    _own_order(request, offer.order_id)
    trips = request.data.get("trips")
    allocation = order_services.accept_offer(offer, int(trips) if str(trips or "").isdigit() else None)
    return Response({"ok": True, "allocation": allocation.id})


@api_view(["POST"])
@validation_errors
def sign_contract(request, pk):
    """Підпис договору-заявки (імітація КЕП): спершу замовник, потім перевізник."""
    allocation = get_object_or_404(Allocation.objects.select_related("order"), pk=pk)
    ids = access.company_ids(request.user)
    S = Allocation.ContractStatus
    if allocation.order.customer_id in ids and allocation.contract_status == S.DRAFT:
        side = "customer"
    elif allocation.carrier_id in ids and allocation.contract_status == S.SIGNED_CUSTOMER:
        side = "carrier"
    elif allocation.order.customer_id in ids or allocation.carrier_id in ids:
        raise ValidationError("Зараз черга підпису іншої сторони.")
    else:
        return Response({"detail": "Не знайдено."}, status=status.HTTP_404_NOT_FOUND)
    order_services.sign_contract(allocation, side)
    return Response({"ok": True, "side": side})


# --- Перевізник: доступні замовлення (Р-1) -------------------------------------------------

def market_orders(user):
    """Опубліковані замовлення з вільними рейсами, для яких у перевізника є свій причіп потрібного типу."""
    carriers = access.companies(user).filter(is_carrier=True)
    bodies = Trailer.objects.filter(carrier__in=carriers, is_active=True).values_list("body", flat=True)
    return (
        Order.objects.filter(status=Order.Status.PUBLISHED, body__in=set(bodies))
        .exclude(customer__in=carriers)
        .select_related("customer", "shipper", "consignee", "loading_point", "unloading_point", "cargo_type")
        .order_by("date_from")
    )


@api_view(["GET"])
def market(request):
    rows = [o for o in market_orders(request.user) if o.free_trips > 0]
    ctx = {"request": request}
    return Response([
        {**s.MarketOrderSerializer(o, context=ctx).data} for o in rows
    ])


@api_view(["POST"])
@validation_errors
def make_offer(request, pk):
    order = get_object_or_404(market_orders(request.user), pk=pk)
    carrier = acting_company(request.user, "carrier", request.data.get("carrier"))
    offer = Offer(
        order=order, carrier=carrier, rate=request.data.get("rate"), trips=request.data.get("trips"),
        comment=request.data.get("comment") or "",
    )
    offer.full_clean()
    offer.save()
    return Response({"ok": True, "offer": offer.id}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def withdraw_offer(request, pk):
    offer = get_object_or_404(
        Offer.objects.filter(carrier_id__in=access.company_ids(request.user)), pk=pk
    )
    if offer.status != Offer.Status.PENDING:
        raise ValidationError("Відкликати можна лише нову пропозицію.")
    offer.status = Offer.Status.WITHDRAWN
    offer.save(update_fields=["status"])
    return Response({"ok": True})


# --- Перевізник: призначення машини на рейс (Р-2) ------------------------------------------

@api_view(["POST"])
@validation_errors
def create_trip(request):
    """Рейс у межах своєї частини: тягач і дата; причіп і водій — з прив'язок на цю дату."""
    allocation = get_object_or_404(
        Allocation.objects.filter(carrier_id__in=access.company_ids(request.user)),
        pk=request.data.get("allocation") or 0,
    )
    tractor = get_object_or_404(access.tractors(request.user), pk=request.data.get("tractor") or 0)
    trip = Trip(allocation=allocation, tractor=tractor, date=request.data.get("date"))
    trip.full_clean()
    trip.save()
    return Response(s.TripListSerializer(trip, context={"request": request}).data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def cancel_trip(request, pk):
    trip = get_object_or_404(Trip.objects.filter(
        Q(allocation__carrier_id__in=access.company_ids(request.user))
    ), pk=pk)
    if trip.status != Trip.Status.PLANNED:
        raise ValidationError("Скасувати можна лише запланований рейс; далі — через спір.")
    trip.status = Trip.Status.CANCELLED
    trip.save(update_fields=["status"])
    return Response({"ok": True})
