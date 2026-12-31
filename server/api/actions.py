"""Дії угоди з кабінетів: замовлення → пропозиції → розподіл → договір-заявка → рейси.

Бізнес-правила живуть у моделях і services.py (їх же використовує адмінка). Тут — лише
перевірка, ХТО діє: кожна дія дозволена тільки відповідній стороні угоди.
"""

import functools
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, IntegerField, OuterRef, Q, Subquery, Sum, Value, prefetch_related_objects
from django.db.models.functions import Ceil, Coalesce
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from audit.services import log
from billing import tariffs
from companies import roles as perm
from companies.models import Company
from fleet.models import BodyType, LicenseCategory, Trailer, catalog_entries
from integrations import outbox as integration_outbox  # інтеграції
from notifications import driver as driver_push  # push водію
from market import services as market_services
from notifications import events as notify
from orders import services as order_services
from orders.models import Allocation, CargoType, Offer, Order, VatRate
from points.models import Point, PointLink
from points.routes import road_route
from queues import alerts as queue_alerts, services as queue_services  # черга (хвиля 2)
from trips import change_services as trip_changes
from trips import services as trip_services
from trips.models import Trip

from . import access, bulk, filters, serializers as s
from .pagination import paginated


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
    access.require_not_blocked(company)
    return company


# --- Довідники для форми замовлення ----------------------------------------------------------

@api_view(["GET"])
def catalog(request):
    """Вид вантажу, типи кузова й категорії посвідчень (довідники оператора, ОП-4). У форми — лише
    активні значення. Відправники й одержувачі — окремо (`catalog_parties`), лише для акредитованих."""
    return Response({
        "cargo_types": [
            {"id": c.id, "name": c.name, "needs_temperature": c.needs_temperature, "default_body": c.default_body,
             "vat_rate": c.vat_rate}
            for c in CargoType.objects.order_by("name")
        ],
        "bodies": [{"value": c, "label": n} for c, n, active in catalog_entries(BodyType) if active],
        "license_categories": [
            {"value": c, "label": n} for c, n, active in catalog_entries(LicenseCategory) if active
        ],
        "rate_units": [{"value": v, "label": l} for v, l in Order.RateUnit.choices],
        "vat_rates": [{"value": v, "label": l} for v, l in VatRate.choices],  # хвиля 5
    })


PARTIES_NOT_ACCREDITED = (
    "Список вантажовідправників і вантажоодержувачів відкривається після акредитації вашої компанії: "
    "завантажте документи в розділі «Компанія» й дочекайтеся перевірки оператора."
)
# До акредитації замовник готує чернетку з власною компанією як відправником чи одержувачем (рішення
# 28.12.2026, хвиля Г-1): повний список і публікація — після перевірки оператора.
PARTIES_LIMITED = (
    "До акредитації можна обрати лише власну компанію як відправника чи одержувача й зберегти чернетку. "
    "Повний список і публікація замовлення відкриються після перевірки вашої компанії оператором: "
    "завантажте документи в розділі «Компанія»."
)


def _accredited(user) -> bool:
    return access.companies(user).exclude(accreditation=Company.Accreditation.NONE).exists()


@api_view(["GET"])
def catalog_parties(request):
    """З-2. Відправники й одержувачі з їхніми точками для форми замовлення. Там коди ЄДРПОУ, адреси й
    координати складів, тож довідник бачать лише акредитовані компанії (рішення 28.12.2026); решті — 403."""
    mine = access.companies(request.user)
    if not mine.exists():
        raise PermissionDenied(PARTIES_NOT_ACCREDITED)
    limited = not _accredited(request.user)

    def companies(role, use):
        # Точки компанії — ті, з якими вона пов'язана: власник, додала, користувалася (Д-1)
        points = list(
            Point.objects.filter(is_active=True, use__in=[use, Point.Use.BOTH])
            .filter(Q(company__isnull=False) | Q(links__isnull=False)).distinct().order_by("name")
        )
        owners = {}
        for p in points:
            owners.setdefault(p.company_id, set()).add(p.id)
        for link in PointLink.objects.filter(point__in=points).values_list("company_id", "point_id"):
            owners.setdefault(link[0], set()).add(link[1])
        result = []
        base = mine if limited else Company.objects.all()
        for c in base.filter(**{f"is_{role}": True}).order_by("name"):
            pts = [p for p in points if p.id in owners.get(c.id, ())]
            if pts or not limited:
                result.append({**s.CompanyBriefSerializer(c).data, "points": s.PointBriefSerializer(pts, many=True).data})
        return result

    def catalog_points(use):
        """Увесь довідник: замовник може вибрати склад, з яким відправник ще не працював на платформі."""
        if limited:
            return []
        qs = Point.objects.filter(is_active=True, use__in=[use, Point.Use.BOTH]).order_by("name")
        return s.PointBriefSerializer(qs, many=True).data

    return Response({
        "shippers": companies("shipper", Point.Use.LOADING),
        "consignees": companies("consignee", Point.Use.UNLOADING),
        "loading_points": catalog_points(Point.Use.LOADING),
        "unloading_points": catalog_points(Point.Use.UNLOADING),
        "limited": PARTIES_LIMITED if limited else None,
    })


# --- Замовник ------------------------------------------------------------------------------

ORDER_FIELDS = [
    "cargo_name", "cargo_price_per_t", "packaging", "accompanying_docs", "total_t", "trip_t", "body",
    "temperature", "date_from", "date_to", "rate_unit", "budget_rate", "distance_km", "notes",
    # години вікна завантаження (хвиля 4)
    "loading_time_from", "loading_time_to",
    # умови простою (розділ 5): окремо для завантаження й вивантаження
    "loading_free_hours", "loading_idle_rate", "unloading_free_hours", "unloading_idle_rate",
    # компенсація холостої подачі при скасуванні рейсу замовником (ПС-19)
    "idle_run_percent",
    # примітки до точок саме в цьому замовленні (Д-1)
    "loading_point_note", "unloading_point_note",
    # компенсації недовозу (задача 2.7, ПС-11, ПС-14)
    "natural_loss_percent", "scale_tolerance_percent", "freight_weight",
    # ставка ПДВ вантажу (хвиля 5); порожньо — з довідника вантажів
    "vat_rate",
]
ORDER_FKS = ["shipper", "consignee", "loading_point", "unloading_point", "cargo_type"]


@api_view(["POST"])
@validation_errors
def create_order(request):
    """З-2. Нове замовлення (чернетка). Створює лише замовник."""
    data = request.data
    access.require(request.user, perm.ORDERS)
    customer = acting_company(request.user, "customer", data.get("customer"))
    if data.get("publish"):
        access.require_accreditation(customer)
    order = Order(customer=customer, created_by=request.user)
    for f in ORDER_FIELDS:
        value = data.get(f)
        if value not in (None, ""):
            setattr(order, f, value)
    for f in ORDER_FKS:
        value = data.get(f)
        setattr(order, f"{f}_id", int(value) if str(value or "").isdigit() else None)
    if not _accredited(request.user):
        own = set(access.company_ids(request.user))
        for f in ("shipper", "consignee"):
            if getattr(order, f"{f}_id") not in (None, *own):
                raise ValidationError({f: [PARTIES_LIMITED]})
    order.full_clean()
    with transaction.atomic():
        order.save()
        if data.get("publish"):
            order_services.publish(order)
            _log_published(request.user, order)
            tariffs.grant_welcome(order, request.user)  # пільговий перший місяць новому замовнику
            market_services.order_published_later(order)  # карта замовлень: збережені пошуки
    return Response(s.OrderDetailSerializer(order, context={"request": request}).data, status=status.HTTP_201_CREATED)


# --- Журнал ключових дій угоди (ОП-5). Пишемо тут, у шарі API: хто діяв і для якої компанії. ---

def _log_published(user, order: Order) -> None:
    log(user, "order_published", order,
        f"Опубліковано замовлення №{order.number}: {order.cargo_name}, {order.total_t} т", company=order.customer)


def _own_order(request, pk, action=perm.ORDERS) -> Order:
    order = get_object_or_404(access.orders(request.user), pk=pk)
    if access.CUSTOMER not in access.roles_in_order(request.user, order):
        raise PermissionDenied("Це може зробити лише замовник.")
    access.require(request.user, action)
    return order


@api_view(["POST"])
@validation_errors
def publish_order(request, pk):
    order = _own_order(request, pk)
    access.require_accreditation(order.customer)
    with transaction.atomic():
        order_services.publish(order)
        _log_published(request.user, order)
        tariffs.grant_welcome(order, request.user)  # пільговий перший місяць новому замовнику
        market_services.order_published_later(order)  # карта замовлень: збережені пошуки
    _fill_road_distance(order)
    return Response({"ok": True})


def _fill_road_distance(order: Order) -> None:
    """Відстань дорогами — із сервісу маршрутів, якщо замовник її не вказав. Поза транзакцією: зовнішній
    запит не тримає базу, а збій сервісу не скасовує публікацію."""
    if order.distance_km:
        return
    route = road_route(order.loading_point, order.unloading_point)
    if route:
        order.distance_km = round(route.km)
        order.save(update_fields=["distance_km"])


@api_view(["POST"])
@validation_errors
def complete_order(request, pk):
    """Замовник завершує замовлення вручну з причиною: вага не добрана, але нових рейсів не буде.
    Коли обсяг доставлено, замовлення завершується само (trips.services.complete_order_if_done)."""
    order = _own_order(request, pk)
    access.require_writable(request.user)
    with transaction.atomic():
        order = trip_services.complete_order(order, request.data.get("reason") or "", request.user)
        notify.order_closed(order, trip_services.order_carriers(order), request.user)
    return Response({"ok": True, "status": order.status})


@api_view(["POST"])
@validation_errors
def cancel_order(request, pk):
    """Замовник скасовує замовлення з причиною, доки не призначено жодного рейсу. Перевізники з
    договорами й пропозиціями отримують сповіщення."""
    order = _own_order(request, pk)
    access.require_writable(request.user)
    with transaction.atomic():
        was_draft = order.status == Order.Status.DRAFT
        order = trip_services.cancel_order(order, request.data.get("reason") or "", request.user)
        if not was_draft:
            notify.order_closed(order, trip_services.order_carriers(order, with_offers=True), request.user)
    return Response({"ok": True, "status": order.status})


@api_view(["POST"])
@validation_errors
def change_order_window(request, pk):
    """Замовник змінює вікно завантаження (дати й/або години) з причиною — окрема дія (хвиля 4).
    Тіло: {date_from, date_to, loading_time_from, loading_time_to, reason}; відсутнє поле — без змін.
    Журнал дій; сповіщення перевізникам із договорами, відправнику й водіям запланованих рейсів."""
    order = _own_order(request, pk)
    access.require_writable(request.user)
    values = {f: request.data[f] for f in order_services.WINDOW_FIELDS if f in request.data}
    with transaction.atomic():
        change = order_services.change_window(order, values, request.data.get("reason") or "")
        order.refresh_from_db()
        why = f" Причина: {change['reason']}" if change["reason"] else ""
        log(request.user, "order_window_changed", order,
            f"Змінено вікно завантаження замовлення №{order.number}: {change['old']} → {change['new']}.{why}",
            company=order.customer)
        if order.status != Order.Status.DRAFT:
            carriers = [a.carrier for a in order.allocations.select_related("carrier")]
            notify.order_window_changed(order, change, carriers, request.user)
    return Response(s.OrderDetailSerializer(order, context={"request": request}).data)


@api_view(["POST"])
@validation_errors
def accept_offer(request, pk):
    """Замовник приймає пропозицію повністю або на частину рейсів."""
    offer = get_object_or_404(Offer.objects.select_related("order"), pk=pk)
    order = _own_order(request, offer.order_id, perm.DECIDE)
    access.require_accreditation(order.customer)
    if offer.carrier.blocked_at is not None:
        raise ValidationError("Перевізника заблоковано оператором платформи: прийняти його пропозицію не можна.")
    trips = request.data.get("trips")
    pending = list(order.offers.filter(status=Offer.Status.PENDING).exclude(pk=offer.pk).values_list("pk", flat=True))
    with transaction.atomic():
        allocation = order_services.accept_offer(offer, int(trips) if str(trips or "").isdigit() else None)
        log(request.user, "offer_accepted", allocation,
            f"Прийнято пропозицію {offer.carrier} до замовлення №{order.number}: {allocation.trips} рейс(ів) "
            f"за ставкою {allocation.rate}", company=order.customer)
        rejected = Offer.objects.filter(pk__in=pending, status=Offer.Status.REJECTED).select_related("carrier")
        notify.offers_decided(offer, allocation, rejected, request.user)
    return Response({"ok": True, "allocation": allocation.id})


@api_view(["POST"])
@validation_errors
def sign_contract(request, pk):
    """Підпис договору-заявки (імітація КЕП): спершу замовник, потім перевізник."""
    allocation = get_object_or_404(Allocation.objects.select_related("order"), pk=pk)
    ids = access.company_ids(request.user)
    S = Allocation.ContractStatus
    if allocation.own_fleet and allocation.order.customer_id in ids:  # власний транспорт
        raise ValidationError("Свій транспорт: договору-заявки немає, підписувати нічого.")
    if allocation.order.customer_id in ids and allocation.contract_status == S.DRAFT:
        side = "customer"
    elif allocation.carrier_id in ids and allocation.contract_status == S.SIGNED_CUSTOMER:
        side = "carrier"
    elif allocation.order.customer_id in ids or allocation.carrier_id in ids:
        raise ValidationError("Зараз черга підпису іншої сторони.")
    else:
        return Response({"detail": "Не знайдено."}, status=status.HTTP_404_NOT_FOUND)
    access.require(request.user, perm.SIGN)
    access.require_accreditation(allocation.order.customer if side == "customer" else allocation.carrier)
    other = allocation.carrier if side == "customer" else allocation.order.customer
    if other.blocked_at is not None:
        raise ValidationError(f"{other} заблоковано оператором платформи: підписати договір зараз не можна.")
    with transaction.atomic():
        allocation = order_services.sign_contract(allocation, side)
        company = allocation.order.customer if side == "customer" else allocation.carrier
        who = "замовник" if side == "customer" else "перевізник"
        done = " Договір підписано обома сторонами." if allocation.contract_status == S.SIGNED else ""
        log(request.user, "contract_signed", allocation,
            f"Договір-заявку {allocation.contract_number or f'до замовлення №{allocation.order.number}'} "
            f"підписав {who} ({company}).{done}", company=company)
        notify.contract_signed(allocation, side, request.user)
    return Response({"ok": True, "side": side})


# --- Перевізник: доступні замовлення (Р-1) -------------------------------------------------

def market_orders(user):
    """Опубліковані замовлення з вільними рейсами, для яких у перевізника є свій причіп потрібного типу."""
    carriers = access.companies(user).filter(is_carrier=True)
    bodies = Trailer.objects.filter(carrier__in=carriers, is_active=True).values_list("body", flat=True)
    return (
        Order.objects.filter(status=Order.Status.PUBLISHED, body__in=set(bodies))
        .exclude(customer__in=carriers)
        .exclude(customer__blocked_at__isnull=False)  # заблокована компанія не торгує (ОП-2)
        .select_related("customer", "shipper", "consignee", "loading_point", "unloading_point", "cargo_type")
        .order_by("date_from")
    )


def with_free_trips(qs):
    """Лише замовлення з вільними рейсами — умова в базі, а не перебором кожного замовлення."""
    allocated = (
        Allocation.objects.filter(order=OuterRef("pk")).order_by().values("order")
        .annotate(n=Sum("trips")).values("n")
    )
    return (
        qs.filter(total_t__gt=0, trip_t__gt=0)
        .annotate(_allocated=Coalesce(Subquery(allocated, output_field=IntegerField()), Value(0)),
                  _planned=Ceil(F("total_t") / F("trip_t")))
        .filter(_planned__gt=F("_allocated"))
    )


@api_view(["GET"])
def market(request):
    """Р-1. Пошук і дати — `filters.filter_orders`; сторінки — з ?limit= (див. pagination.py)."""
    # карта замовлень: ті самі фільтри для списку, карти й збережених пошуків (market/filters.py)
    qs = market_services.orders_for(request.user, request.query_params).order_by("date_from", "id")

    def serialize(rows):
        prefetch_related_objects(rows, bulk.ALLOCATIONS)
        ctx = {"request": request, "bulk": bulk.orders_context(request.user, rows, my_offers=True)}
        return s.MarketOrderSerializer(rows, many=True, context=ctx).data

    return paginated(request, qs, serialize)


@api_view(["POST"])
@validation_errors
def make_offer(request, pk):
    order = get_object_or_404(market_orders(request.user), pk=pk)
    access.require(request.user, perm.OFFERS)
    carrier = acting_company(request.user, "carrier", request.data.get("carrier"))
    access.require_accreditation(carrier)
    offer = Offer(
        order=order, carrier=carrier, rate=request.data.get("rate"), trips=request.data.get("trips"),
        comment=request.data.get("comment") or "",
    )
    offer.full_clean()
    with transaction.atomic():
        offer.save()
        log(request.user, "offer_made", offer,
            f"Пропозиція до замовлення №{order.number}: {offer.trips} рейс(ів) за ставкою {offer.rate}",
            company=carrier)
        notify.offer_made(offer, request.user)
    return Response({"ok": True, "offer": offer.id}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def withdraw_offer(request, pk):
    access.require_writable(request.user)
    access.require(request.user, perm.OFFERS)
    offer = get_object_or_404(
        Offer.objects.filter(carrier_id__in=access.company_ids(request.user)), pk=pk
    )
    if offer.status != Offer.Status.PENDING:
        raise ValidationError("Відкликати можна лише нову пропозицію.")
    offer.status = Offer.Status.WITHDRAWN
    with transaction.atomic():
        offer.save(update_fields=["status"])
        log(request.user, "offer_withdrawn", offer, f"Відкликано пропозицію до замовлення №{offer.order.number}",
            company=offer.carrier)
    return Response({"ok": True})


# --- Перевізник: призначення машини на рейс (Р-2) ------------------------------------------

@api_view(["POST"])
@validation_errors
def create_trip(request):
    """Рейс у межах своєї частини: тягач і дата; причіп і водій — з прив'язок на цю дату."""
    access.require_writable(request.user)
    access.require(request.user, perm.TRIPS)
    allocation = get_object_or_404(
        Allocation.objects.filter(carrier_id__in=access.company_ids(request.user)),
        pk=request.data.get("allocation") or 0,
    )
    tractor = get_object_or_404(access.tractors(request.user), pk=request.data.get("tractor") or 0)
    trip = Trip(allocation=allocation, tractor=tractor, date=request.data.get("date"))
    trip.full_clean()
    with transaction.atomic():
        trip.save()
        # черга (хвиля 2): слот завантаження при призначенні; обов'язковий запис — без слоту рейсу немає
        slot_visit = queue_services.check_booking_on_create(trip, request.data.get("slot"), request.user)
        log(request.user, "trip_created", trip,
            f"Рейс ТТН {trip.ttn_number} на {trip.date}: тягач {tractor.plate}, замовлення №{allocation.order.number}",
            company=allocation.carrier)
        notify.trip_assigned(trip, request.user)
        if slot_visit is not None:
            queue_alerts.slot_booked(slot_visit, request.user)
    return Response(s.TripListSerializer(trip, context={"request": request}).data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def cancel_trip(request, pk):
    access.require_writable(request.user)
    access.require(request.user, perm.TRIP_CANCEL)
    trip = get_object_or_404(Trip.objects.filter(
        Q(allocation__carrier_id__in=access.company_ids(request.user))
    ), pk=pk)
    if trip.status != Trip.Status.PLANNED:
        raise ValidationError("Скасувати можна лише запланований рейс; далі — через спір.")
    trip.status = Trip.Status.CANCELLED
    with transaction.atomic():
        trip.save(update_fields=["status"])
        log(request.user, "trip_cancelled", trip, f"Скасовано запланований рейс ТТН {trip.ttn_number}",
            company=trip.allocation.carrier)
        # запити на зміну за скасованим рейсом більше не потрібні (trips/change_services.py)
        trip_changes.withdraw_pending(trip, "Рейс скасовано перевізником")
        # останній незавершений рейс скасовано, а обсяг уже доставлено — замовлення завершується
        trip_services.complete_order_if_done(trip.order)
        driver_push.trip_cancelled(trip, "скасовано перевізником")  # push водію
        integration_outbox.trip_event(trip, "trip.status_changed")  # інтеграції: подія для облікових систем
    return Response({"ok": True})


# --- Перебіг рейсу з кабінетів: відправник (В-3), одержувач (О-3), диспетчер перевізника ------

def parse_weight(value) -> Decimal:
    """Вага за талоном: «24,78» або «24.78», від 0 до 100 т."""
    try:
        v = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, TypeError):
        raise ValidationError("Вкажіть вагу числом, напр. 24,78.")
    if not v.is_finite() or v <= 0 or v > 100:
        raise ValidationError("Вага має бути від 0 до 100 т.")
    return v


trip_roles = access.trip_roles  # перенесено в access.py (видимість за роллю)


# крок: хто може його зробити
TRIP_STEPS = {
    "arrive_loading": {access.SHIPPER, access.CARRIER},
    "load": {access.SHIPPER, access.CARRIER},
    "arrive_unloading": {access.CONSIGNEE, access.CARRIER},
    "deliver": {access.CONSIGNEE, access.CARRIER},
    "sign": {access.SHIPPER, access.CONSIGNEE},
}


@api_view(["POST"])
@validation_errors
def trip_step(request, pk, step):
    access.require_writable(request.user)
    access.require(request.user, perm.TRIPS)
    trip = get_object_or_404(access.trips(request.user).select_related("allocation__order"), pk=pk)
    if step not in TRIP_STEPS:
        return Response({"detail": "Невідома дія."}, status=status.HTTP_404_NOT_FOUND)
    roles = trip_roles(request.user, trip)
    if not roles & TRIP_STEPS[step]:
        raise PermissionDenied("Цей крок робить інша сторона рейсу.")
    data, user = request.data, request.user
    ticket = (data.get("ticket") or "").strip()[:30]

    if step == "arrive_loading":
        trip_services.arrive_loading(trip, user)
    elif step == "load":
        trip_services.load(trip, parse_weight(data.get("weight")), ticket, user)
    elif step == "arrive_unloading":
        trip_services.arrive_unloading(trip, user)
    elif step == "deliver":
        trip_services.deliver(trip, parse_weight(data.get("weight")), ticket, user,
                              damage_note=(data.get("damage_note") or "").strip()[:2000])
    elif step == "sign":
        # Одержувач підписує е-ТТН і акт після приймання; відправник — е-ТТН після завантаження
        if access.CONSIGNEE in roles and trip.status == Trip.Status.DELIVERED and not trip.signed_consignee_at:
            side = "consignee"
        elif access.SHIPPER in roles and not trip.signed_shipper_at:
            side = "shipper"
        else:
            raise ValidationError("Немає що підписувати: ваш підпис уже стоїть або ще не час.")
        trip_services.sign_ttn(trip, side, user)
    trip.refresh_from_db()
    notify.trip_progress(trip, step, user)
    return Response(s.TripDetailSerializer(trip, context={"request": request}).data)


# --- Документи: договір-заявка (лише сторонам договору) ------------------------------------

@api_view(["GET"])
def contract(request, pk):
    allocation = get_object_or_404(
        Allocation.objects.select_related("order__customer", "carrier", "order__loading_point",
                                          "order__unloading_point", "order__shipper", "order__consignee"),
        pk=pk,
    )
    ids = access.company_ids(request.user)
    if allocation.order.customer_id not in ids and allocation.carrier_id not in ids:
        return Response({"detail": "Договір-заявку бачать лише замовник і перевізник."}, status=status.HTTP_404_NOT_FOUND)
    if allocation.own_fleet:  # власний транспорт: договору сам із собою немає
        return Response({"detail": "Свій транспорт: договору-заявки немає."}, status=status.HTTP_404_NOT_FOUND)
    o = allocation.order
    money = access.sees_money(request.user)  # диспетчер бачить договір без сум (рішення 28.12.2026)
    party = lambda c: {  # noqa: E731
        "title": str(c), "code": c.code, "address": c.legal_address, "iban": c.iban, "bank": c.bank_name,
        "vat": c.vat_number if c.is_vat_payer else "", "phone": c.phone, "email": c.email,
    }
    return Response({
        "number": allocation.contract_number,
        "created_at": allocation.created_at,
        "status": allocation.contract_status,
        "status_display": allocation.get_contract_status_display(),
        "signed_at": allocation.signed_at,
        "customer": party(o.customer),
        "carrier": party(allocation.carrier),
        "order": s.OrderListSerializer(o, context={"request": request}).data,
        "trips": allocation.trips,
        "volume_t": allocation.volume_t,
        "rate": allocation.rate if money else None,
        "rate_unit_display": o.get_rate_unit_display(),
        "amount": allocation.amount if money else None,
        "sees_money": money,
        **_contract_revision_info(allocation, money),  # узгодження договору (хвиля 5)
    })


def _contract_revision_info(allocation: Allocation, money: bool) -> dict:
    """Узгодження договору (хвиля 5): чинна редакція й умови договору (перевизначені або з замовлення)."""
    from orders import contract_terms

    current = contract_terms.current_revision(allocation)
    pending = contract_terms.pending(allocation)
    return {
        "revision": {"number": current.number if current else 1,
                     "at": (current.decided_at or current.created_at) if current else allocation.created_at},
        "pending_revision": pending.number if pending else None,
        "terms": {
            "date_from": allocation.date_from, "date_to": allocation.date_to,
            "period_display": allocation.period_display,
            "loading_free_hours": allocation.loading_free_hours,
            "loading_idle_rate": allocation.loading_idle_rate if money else None,
            "unloading_free_hours": allocation.unloading_free_hours,
            "unloading_idle_rate": allocation.unloading_idle_rate if money else None,
            "loss_norm_percent": allocation.loss_norm_percent,
            "cargo_price_per_t": allocation.cargo_price_per_t,
            "payment_days": allocation.payment_days,
            "special_terms": allocation.special_terms,
        },
    }
