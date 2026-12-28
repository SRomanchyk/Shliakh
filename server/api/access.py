"""Правило доступу «кожен бачить лише своє» (розділ 7 структури).

Усі запити кабінетів беруть дані лише через ці функції. Чужий запис для користувача просто
не існує: за прямим посиланням він отримає «не знайдено», а не «заборонено».

Оператор платформи працює в адмінці Django; тут навіть суперкористувач бачить лише
компанії, у яких він працює.
"""

from django.db.models import Q, QuerySet
from rest_framework.exceptions import PermissionDenied

from companies.models import Company, Membership
from fleet.models import Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling
from orders.models import Allocation, Offer, Order
from points.models import Point
from trips.models import Trip

CUSTOMER, CARRIER, SHIPPER, CONSIGNEE = "customer", "carrier", "shipper", "consignee"


def company_ids(user) -> set[int]:
    """Компанії, у яких користувач має активний доступ."""
    if not user or not user.is_authenticated or not user.is_active:
        return set()
    cached = getattr(user, "_shliakh_company_ids", None)
    if cached is None:
        cached = set(
            Membership.objects.filter(user=user, is_active=True).values_list("company_id", flat=True)
        )
        user._shliakh_company_ids = cached
    return cached


def companies(user) -> QuerySet[Company]:
    return Company.objects.filter(id__in=company_ids(user))


def membership(user) -> Membership | None:
    """Активне членство користувача. Одна людина — одна компанія (рішення 28.12.2026)."""
    if not company_ids(user):
        return None
    return Membership.objects.select_related("company").filter(user=user, is_active=True).first()


NOT_ACCREDITED = "Доступно після акредитації: завантажте документи в розділі «Компанія»."


def require_accreditation(company: Company) -> None:
    """До акредитації компанія заповнює свої дані, але не торгує: не публікує замовлення,
    не подає й не приймає пропозиції, не підписує договір. Інакше — 403 з поясненням."""
    if company.accreditation == Company.Accreditation.NONE:
        raise PermissionDenied(NOT_ACCREDITED)


# --- Автопарк: лише свій -------------------------------------------------------------------

def tractors(user) -> QuerySet[Tractor]:
    return Tractor.objects.filter(carrier_id__in=company_ids(user))


def trailers(user) -> QuerySet[Trailer]:
    return Trailer.objects.filter(carrier_id__in=company_ids(user))


def drivers(user) -> QuerySet[Driver]:
    return Driver.objects.filter(carrier_id__in=company_ids(user))


def driver_assignments(user) -> QuerySet[DriverAssignment]:
    return DriverAssignment.objects.filter(tractor__carrier_id__in=company_ids(user))


def trailer_couplings(user) -> QuerySet[TrailerCoupling]:
    return TrailerCoupling.objects.filter(tractor__carrier_id__in=company_ids(user))


# --- Точки: лише свої ----------------------------------------------------------------------

def points(user) -> QuerySet[Point]:
    return Point.objects.filter(company_id__in=company_ids(user))


# --- Замовлення й рейси: учасникам угоди ---------------------------------------------------

def orders(user) -> QuerySet[Order]:
    """Замовник — свої; відправник і одержувач — де вони вказані;
    перевізник — де він має частину (розподіл). Відкриті замовлення для пропозицій — окремо."""
    ids = company_ids(user)
    return Order.objects.filter(
        Q(customer_id__in=ids) | Q(shipper_id__in=ids) | Q(consignee_id__in=ids)
        | Q(allocations__carrier_id__in=ids)
    ).distinct()


def trips(user) -> QuerySet[Trip]:
    """Замовник — усі рейси своїх замовлень; перевізник — лише свої;
    відправник — що вантажаться в нього; одержувач — що їдуть до нього."""
    ids = company_ids(user)
    return Trip.objects.filter(
        Q(allocation__order__customer_id__in=ids)
        | Q(allocation__carrier_id__in=ids)
        | Q(allocation__order__shipper_id__in=ids)
        | Q(allocation__order__consignee_id__in=ids)
    ).distinct()


def roles_in_order(user, order: Order) -> set[str]:
    """Ким користувач є в цьому замовленні (через свої компанії). Запам'ятовується на час запиту."""
    cache = getattr(user, "_shliakh_order_roles", None)
    if cache is None:
        cache = user._shliakh_order_roles = {}
    if order.pk in cache:
        return cache[order.pk]
    ids = company_ids(user)
    roles = cache[order.pk] = set()
    if order.customer_id in ids:
        roles.add(CUSTOMER)
    if order.shipper_id in ids:
        roles.add(SHIPPER)
    if order.consignee_id in ids:
        roles.add(CONSIGNEE)
    if order.allocations.filter(carrier_id__in=ids).exists():
        roles.add(CARRIER)
    return roles


def visible_allocations(user, order: Order) -> QuerySet[Allocation]:
    """Замовник, відправник і одержувач бачать усі частини; перевізник — лише свої."""
    roles = roles_in_order(user, order)
    qs = order.allocations.select_related("carrier")
    if roles & {CUSTOMER, SHIPPER, CONSIGNEE}:
        return qs
    return qs.filter(carrier_id__in=company_ids(user))


def visible_offers(user, order: Order) -> QuerySet[Offer]:
    """Пропозиції бачить замовник; перевізник — лише свої; іншим — нічого."""
    roles = roles_in_order(user, order)
    qs = order.offers.select_related("carrier")
    if CUSTOMER in roles:
        return qs
    return qs.filter(carrier_id__in=company_ids(user))


def sees_freight_price(user, order: Order, allocation: Allocation | None = None) -> bool:
    """Ціну фрахту бачить замовник повністю, перевізник — лише свою."""
    ids = company_ids(user)
    if order.customer_id in ids:
        return True
    return allocation is not None and allocation.carrier_id in ids


def sees_driver_contacts(user, trip: Trip) -> bool:
    """Телефон водія — персональні дані: його бачить лише перевізник-роботодавець."""
    return trip.allocation.carrier_id in company_ids(user)
