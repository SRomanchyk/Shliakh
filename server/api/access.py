"""Правило доступу «кожен бачить лише своє» (розділ 7 структури).

Усі запити кабінетів беруть дані лише через ці функції. Чужий запис для користувача просто
не існує: за прямим посиланням він отримає «не знайдено», а не «заборонено».

Оператор платформи працює в адмінці Django; тут навіть суперкористувач бачить лише
компанії, у яких він працює.
"""

from django.db.models import Q, QuerySet
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, BasePermission

from companies import roles as perm
from companies.models import Company, Membership
from fleet.models import Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling
from orders.models import Allocation, Offer, Order
from points.models import Point, points_of
from trips.models import SiteReport, Trip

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
    if not hasattr(user, "_shliakh_membership"):  # запам'ятовуємо на час запиту
        user._shliakh_membership = (
            Membership.objects.select_related("company").filter(user=user, is_active=True).first()
        )
    return user._shliakh_membership


# --- Права за посадами (docs/roles-draft.md; правила — companies/roles.py) ------------------

def can(user, action: str) -> bool:
    """Чи дозволена користувачеві дія за його посадою (компанія з однієї людини може все)."""
    return perm.allowed(membership(user), action)


def require(user, action: str) -> None:
    """Перевірка на сервері для кожної дії: без права за посадою — 403 з поясненням."""
    if not can(user, action):
        raise PermissionDenied(perm.DENIED[action])


def sees_money(user) -> bool:
    """Суми за рейси (фрахт, комісія, рахунки, простій у грн) бачать керівник, логіст і бухгалтер.
    Диспетчер — ні (рішення 28.12.2026); ціну своєї пропозиції й бюджет на ринку бачить, щоб подати її."""
    if not hasattr(user, "_shliakh_money"):
        user._shliakh_money = can(user, perm.MONEY)
    return user._shliakh_money


NOT_ACCREDITED = "Доступно після акредитації: завантажте документи в розділі «Компанія»."


# --- Блокування оператором (ОП-2) ----------------------------------------------------------

def blocked_text(company: Company) -> str:
    return (f"Компанію заблоковано оператором: {company.block_reason or 'причину не вказано'}. "
            "Кабінет доступний лише для перегляду. Зверніться до оператора платформи.")


def require_not_blocked(company: Company) -> None:
    """Заблокована компанія нічого не змінює й не торгує: 403 з поясненням."""
    if company.blocked_at is not None:
        raise PermissionDenied(blocked_text(company))


def blocked_company(user) -> Company | None:
    """Компанія користувача, якщо її заблоковано; інакше None."""
    m = membership(user)
    return m.company if m and m.company.blocked_at is not None else None


def require_writable(user) -> None:
    """Перевірка на початку кожної дії на запис: працівник заблокованої компанії отримує 403."""
    company = blocked_company(user)
    if company is not None:
        raise PermissionDenied(blocked_text(company))


class NotBlocked(BasePermission):
    """Центральна перевірка для всього API кабінетів: працівникам заблокованої компанії —
    лише перегляд (GET), будь-який запис → 403 з причиною блокування.

    Підключається в `REST_FRAMEWORK["DEFAULT_PERMISSION_CLASSES"]` поруч з `IsAuthenticated`
    (налаштування — у `config/settings.py`). Сторінки з власними `permission_classes`
    (вхід, вихід, реєстрація, сторінка водія) її не використовують.
    """

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        company = blocked_company(request.user)
        if company is None:
            return True
        self.message = blocked_text(company)
        return False


def require_accreditation(company: Company) -> None:
    """До акредитації компанія заповнює свої дані, але не торгує: не публікує замовлення,
    не подає й не приймає пропозиції, не підписує договір. Інакше — 403 з поясненням.
    Заблокована оператором компанія не торгує взагалі."""
    require_not_blocked(company)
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


# --- Точки: «мої» — власник або пов'язана компанія (спільний довідник, Д-1) ------------------

def points(user) -> QuerySet[Point]:
    return points_of(company_ids(user))


# --- Замовлення й рейси: учасникам угоди ---------------------------------------------------

def orders(user) -> QuerySet[Order]:
    """Замовник — свої; відправник і одержувач — де вони вказані;
    перевізник — де він має частину (розподіл). Відкриті замовлення для пропозицій — окремо."""
    ids = company_ids(user)
    return Order.objects.filter(
        Q(customer_id__in=ids) | Q(shipper_id__in=ids) | Q(consignee_id__in=ids)
        | Q(allocations__carrier_id__in=ids)
    ).distinct()


# Машина виїхала із завантаження («Завантажено»): з цього моменту рейс цікавить одержувача, а не відправника.
LOADED = Q(departed_loading_at__isnull=False)


def _trip_parties_q(ids, *, shipper: Q, consignee: Q) -> Q:
    return (
        Q(allocation__order__customer_id__in=ids)
        | Q(allocation__carrier_id__in=ids)
        | (Q(allocation__order__shipper_id__in=ids) & shipper)
        # переадресація: одержувач — поточний (рейсу, якщо його змінено, інакше замовлення); старий одержувач
        # після переадресації рейс більше не бачить
        | (Trip.consignee_q(ids) & consignee)
    )


def trips(user) -> QuerySet[Trip]:
    """Рейси, які користувач може відкрити (картка, ТТН, звіт, фото, спір).

    Замовник — усі рейси своїх замовлень; перевізник — лише свої; відправник — що вантажаться в нього
    (і після виїзду — як історія «Відвантажено» для звірки ваги й ТТН, без карти); одержувач — лише
    завантажені машини, що їдуть до нього (вимога Сергія 28.12: склад не бачить заплановані рейси поштучно).
    Компанія в кількох ролях бачить рейс за «найширшою» роллю."""
    ids = company_ids(user)
    return Trip.objects.filter(_trip_parties_q(ids, shipper=Q(), consignee=LOADED)).distinct()


def working_trips(user) -> QuerySet[Trip]:
    """Рейси для «Рейсів» і карти: як `trips`, але відправник бачить лише машини, що ще не виїхали від нього
    (заплановані, прибули, завантаження). Після «Завантажено» рейс для нього — лише в історії `shipped_trips`."""
    ids = company_ids(user)
    return Trip.objects.filter(_trip_parties_q(ids, shipper=~LOADED, consignee=LOADED)).distinct()


def shipped_trips(user) -> QuerySet[Trip]:
    """Історія відправника «Відвантажено»: рейси з його точок, що вже виїхали."""
    return Trip.objects.filter(LOADED, allocation__order__shipper_id__in=company_ids(user))


def trip_roles(user, trip: Trip) -> set[str]:
    """Ким користувач є в цьому рейсі (через свої компанії)."""
    ids = company_ids(user)
    o = trip.allocation.order
    roles = set()
    if trip.allocation.carrier_id in ids:
        roles.add(CARRIER)
    if o.shipper_id in ids:
        roles.add(SHIPPER)
    if trip.cur_consignee_id in ids:  # переадресація: поточний одержувач рейсу
        roles.add(CONSIGNEE)
    if o.customer_id in ids:
        roles.add(CUSTOMER)
    return roles


def is_loaded(trip: Trip) -> bool:
    return trip.departed_loading_at is not None


def shipper_only_after_departure(user, trip: Trip) -> bool:
    """Відправник (не замовник, не перевізник, не одержувач цього рейсу), а машина вже виїхала від нього:
    йому лишаються вага й ТТН для звірки, але не карта, позиція, ETA й події в дорозі."""
    return is_loaded(trip) and trip_roles(user, trip) == {SHIPPER}


def sees_trip_position(user, trip: Trip) -> bool:
    """Карта, позиція, трек, ETA й залишок кілометрів."""
    return not shipper_only_after_departure(user, trip)


def visible_events(user, trip: Trip, events):
    """Журнал рейсу. Відправник після виїзду машини бачить події до виїзду й дії своєї компанії
    (напр. свій підпис е-ТТН), а не те, що відбувається в дорозі й на вивантаженні."""
    if not shipper_only_after_departure(user, trip):
        return list(events)
    ids = company_ids(user)
    mine = set(Membership.objects.filter(company_id__in=ids).values_list("user_id", flat=True))
    return [e for e in events if e.at <= trip.departed_loading_at or e.created_by_id in mine]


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
    """Ціну фрахту бачить замовник повністю, перевізник — лише свою; і лише ті посади, що бачать суми."""
    if not sees_money(user):
        return False
    ids = company_ids(user)
    if order.customer_id in ids:
        return True
    return allocation is not None and allocation.carrier_id in ids


def sees_driver_contacts(user, trip: Trip) -> bool:
    """Телефон водія — персональні дані. Бачать перевізник-роботодавець і замовник (для зв'язку в дорозі,
    рішення Сергія 28.12.2026). Відправник і одержувач бачать лише ПІБ."""
    ids = company_ids(user)
    return trip.allocation.carrier_id in ids or trip.allocation.order.customer_id in ids


def sees_driver_license(user, trip: Trip) -> bool:
    """Номер посвідчення водія в кабінеті бачить лише перевізник. У зафіксованій ТТН (документ після
    завантаження, який підписують і отримують усі сторони) номер є — так вимагає форма ТТН."""
    return trip.allocation.carrier_id in company_ids(user)


# --- Повідомлення складів (хвиля Д-1) --------------------------------------------------------

def visible_site_reports(user, trip: Trip):
    """Повідомлення складів у картці рейсу: перевізнику й замовнику — усі; автору — свої.
    Інший склад (напр. одержувач щодо скарги відправника) їх не бачить."""
    ids = company_ids(user)
    qs = trip.site_reports.select_related("company").order_by("-created_at")
    if trip.allocation.carrier_id in ids or trip.allocation.order.customer_id in ids:
        return qs
    return qs.filter(company_id__in=ids)


def sees_site_report_author(user, report: SiteReport) -> bool:
    """Хто повідомив, бачать замовник, сам автор і оператор (в адмінці). Перевізник у скарзі «машина не
    відповідає ТТН» бачить лише суть (рішення Сергія 28.12.2026); у затримці й відмові автор очевидний
    з самої дії (відправник чи одержувач рейсу), тож його показуємо."""
    ids = company_ids(user)
    if report.company_id in ids or report.trip.allocation.order.customer_id in ids:
        return True
    return report.kind != SiteReport.Kind.MISMATCH
