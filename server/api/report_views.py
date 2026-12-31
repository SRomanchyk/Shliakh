"""Вивантаження реєстрів в Excel (.xlsx; запасний формат — CSV, ?format=csv).

Реєстри (адреса /api/reports/<вид>/): trips — рейси (ТТН), finance — фінанси й резерви,
invoices — рахунки, orders — замовлення, fleet — автопарк (тягачі, причепи, водії, прив'язки),
counterparties — контрагенти, points — мої точки. Хто що вивантажує — docs/roles-by-participant.md,
розділ 8. Формат файлу (числа, дати, заголовки, захист від формул) — api/export.py.

Доступ — лише свої дані (api/access.py): у файл ідуть рівно ті рядки, що на екрані, з тими самими
фільтрами (api/filters.py). Суми (ставка, фрахт, простій у грн, бюджет) — лише тим, хто бачить ціну
фрахту на екрані (замовник — усі, перевізник — свої; посада з правом «суми»); комісію — лише
замовник. Диспетчер отримує файл без стовпців із грошима. Скани документів у файл не потрапляють.

Фільтри (параметри адреси): status — статуси через кому; date_from, date_to — РРРР-ММ-ДД (рейси —
дата рейсу, рахунки — дата рахунку, замовлення — період перетинається); q — пошук, як на екрані;
role — моя роль (customer, carrier, shipper, consignee). Рейси: dispute=1 — лише зі спором
(позначка рейсу), incident=1 — з позначкою «Інцидент». Фінанси: payment — стан оплати
(awaiting, reserved, dispute, paid, refund). Рахунки: kind — freight або commission.
Формат: format=xlsx (типово) або csv; для автопарку в CSV — sheet=tractors|trailers|drivers|
assignments|couplings (CSV має лише один аркуш).
"""

from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.renderers import JSONRenderer
from rest_framework.views import APIView

from billing import freight_bills
from billing import services as billing
from billing.invoices import visible_kinds
from billing.models import FreightBill, Invoice
from companies import roles as perm
from fleet.models import DriverAssignment, TrailerCoupling, active_on
from orders.models import Order
from trips.models import Trip
from trips.services import idle_time

from . import access, bulk, export, filters
from .counterparty_views import ROLE_LABEL as PARTY_ROLE_LABEL, ROLE_ORDER as PARTY_ROLE_ORDER
from .counterparty_views import filtered as filtered_counterparties
from .export import DATE, DATETIME, DECIMAL, HOURS, INT, PERCENT, TONNES, UAH, Col, Export, Sheet, cell  # noqa: F401

CHUNK = 500


# --- Фільтри --------------------------------------------------------------------------------------
# Рядки — рівно ті самі, що в списку кабінету (api/filters.py): той самий пошук, дати, роль.
# Звіт додатково перевіряє параметри й пояснює помилку (400), а не мовчки ігнорує її, як список:
# бухгалтер має знати, що період не застосувався.

def _date(params, key):
    raw = (params.get(key) or "").strip()
    if not raw:
        return None
    try:
        value = parse_date(raw) if len(raw) == 10 else None
    except ValueError:  # правильна форма, але неіснуюча дата, напр. 2027-02-30
        value = None
    if value is None:
        raise ValidationError({"detail": f"Дата {key} має бути у форматі РРРР-ММ-ДД."})
    return value


def _check_common(params, statuses):
    unknown = set(filters.statuses(params)) - set(statuses)
    if unknown:
        raise ValidationError({"detail": f"Невідомий статус: {', '.join(sorted(unknown))}."})
    if params.get("role") and filters.role(params) is None:
        raise ValidationError({"detail": "Невідома роль: customer, carrier, shipper або consignee."})
    _date(params, "date_from")
    _date(params, "date_to")


def filter_trips(qs, params, user=None):
    """Рейси за статусом, періодом (дата рейсу), пошуком і роллю — спільною функцією списків."""
    _check_common(params, Trip.Status.values)
    return filters.filter_trips(qs, params, user)


TRIP_RELATED = (
    "allocation__carrier", "allocation__order__customer", "allocation__order__shipper",
    "allocation__order__consignee", "allocation__order__loading_point", "allocation__order__unloading_point",
    "tractor", "trailer", "driver", "payment",
)


def _sees_money(user) -> bool:
    """Чи є в користувача взагалі доступ до сум: лише замовник і перевізник, і лише посади, що бачать
    суми (диспетчер — ні, рішення 28.12.2026)."""
    return access.sees_money(user) and \
        access.companies(user).filter(Q(is_customer=True) | Q(is_carrier=True)).exists()


def _id_blocks(qs, size=CHUNK):
    """id набору шматками по size, у порядку qs: до кожного шматка пов'язане підвантажується пачкою,
    а весь реєстр у пам'яті не тримається."""
    ids = list(qs.values_list("pk", flat=True))
    for start in range(0, len(ids), size):
        yield ids[start:start + size]


# --- Рейси (ТТН) ----------------------------------------------------------------------------------

def trips_report(request) -> Export:
    user = request.user
    # ті самі рейси, що на екрані: «Рейси» — робочі, ?scope=shipped — історія відправника «Відвантажено»
    scope = access.shipped_trips if request.query_params.get("scope") == "shipped" else access.working_trips
    qs = filter_trips(scope(user), request.query_params, user).select_related(*TRIP_RELATED)
    qs = qs.prefetch_related(
        "queue_visits",  # черга: простій від слоту чи виклику без запиту на рейс
        "change_requests",  # переадресація: доплата — погоджені зміни маршруту для billing.amounts пачкою
    ).order_by("-date", "ttn_number")
    money = _sees_money(user)
    cols = [
        Col("ТТН", width=16), Col("Дата", DATE), Col("Замовлення", INT), Col("Вантаж"), Col("Звідки", width=24),
        Col("Куди", width=24), Col("Тягач", width=11), Col("Причіп", width=11), Col("Водій", width=24),
        Col("Перевізник", width=24), Col("Замовник", width=24), Col("Вантажовідправник", width=24),
        Col("Вантажоодержувач", width=24),
        Col("План, т", TONNES), Col("Завантажено, т", TONNES), Col("Вивантажено, т", TONNES),
        Col("Недостача, т", TONNES),
        Col("Простій понад норму на завантаженні, год", HOURS), Col("Простій понад норму на вивантаженні, год", HOURS),
        Col("Статус", width=14), Col("Відкриті спори", INT), Col("Інцидент з", DATETIME),
        Col("Свій транспорт", width=10),  # власний транспорт замовника: без договору й фрахту
    ]
    if money:
        cols += [Col("Ставка, грн", UAH), Col("Одиниця ставки", width=10), Col("Фрахт, грн", UAH),
                 Col("Простій на завантаженні, грн", UAH), Col("Простій на вивантаженні, грн", UAH),
                 Col("Простій разом, грн", UAH)]

    def rows():
        fees = {}  # ставки плати платформи на цей звіт (один запит на замовника)
        for t in qs.iterator(chunk_size=CHUNK):
            o = t.allocation.order
            idle = idle_time(t)
            row = [
                t.ttn_number, t.date, o.number, o.cargo_name, t.cur_loading_point.name, t.cur_unloading_point.name,
                t.tractor.plate, t.trailer.plate if t.trailer_id else "", t.driver.full_name if t.driver_id else "",
                t.allocation.carrier, o.customer, o.shipper, t.cur_consignee,
                t.planned_t, t.loaded_t, t.unloaded_t, t.shortage_t,
                idle["loading"]["over_hours"], idle["unloading"]["over_hours"], t.get_status_display(),
                t.open_disputes, t.incident_since,
                "так" if t.allocation.own_fleet else "",  # власний транспорт
            ]
            if money:
                if access.sees_freight_price(user, o, t.allocation) and not t.allocation.own_fleet:
                    a = billing.amounts(t, fees)
                    row += [t.allocation.rate, o.rate_suffix, a["freight"], idle["loading"]["amount"],
                            idle["unloading"]["amount"], idle["amount"]]
                else:
                    row += [""] * 6
            yield row

    return Export("reisy", [Sheet("Рейси", cols, rows())])


# --- Фінанси --------------------------------------------------------------------------------------

def fee_rate(a: dict) -> str:
    """Ставка плати платформи текстом: «10 грн/т»; у старих резервах — «3 %»."""
    if a["fee_per_t"] is None:
        return f"{a['percent'].normalize():f} %"
    return f"{a['fee_per_t'].normalize():f} грн/т"


def finance_report(request) -> Export:
    """Як екран «Фінанси»: рейси, де компанія — замовник (з комісією) або перевізник (без неї)."""
    user = request.user
    access.require(user, perm.MONEY)
    ids = access.company_ids(user)
    qs = Trip.objects.filter(Q(allocation__order__customer_id__in=ids) | Q(allocation__carrier_id__in=ids))
    qs = filter_trips(qs, request.query_params, request.user).select_related(*TRIP_RELATED)
    # переадресація: доплата — погоджені зміни маршруту для billing.amounts пачкою
    qs = qs.prefetch_related("invoices", "change_requests", freight_bills.active_lines_prefetch()).order_by(
        "-date", "ttn_number")
    payments = [s for s in (request.query_params.get("payment") or "").split(",") if s]
    if set(payments) - set(billing.STATUS_DISPLAY):
        raise ValidationError({"detail": "Невідомий стан оплати."})
    cols = [
        Col("ТТН", width=16), Col("Дата", DATE), Col("Замовлення", INT), Col("Роль", width=11),
        Col("Контрагент", width=28), Col("Статус рейсу", width=14), Col("Вага, т", TONNES),
        Col("За фактичною вагою", width=10), Col("Ставка, грн", UAH), Col("Одиниця ставки", width=10),
        Col("Фрахт, грн", UAH), Col("Плата платформи, ставка", width=12), Col("Плата платформи, грн", UAH),
        Col("До сплати (фрахт і плата платформи), грн", UAH), Col("Простій понад норму, грн", UAH),
        Col("Зарезервовано, грн", UAH), Col("Дата резерву", DATETIME), Col("Стан оплати", width=20),
        Col("Дата виплати", DATETIME), Col("Рахунки", width=24),
        Col("Заморожено за спором, грн", UAH),
        # переадресація: доплата — погоджена доплата за зміну маршруту й простій на попередній точці
        Col("Доплата за зміну маршруту, грн", UAH), Col("Доплату зарезервовано, грн", UAH),
        Col("Свій транспорт", width=10),  # власний транспорт: без фрахту, плати платформи й резерву
    ]

    def rows():
        fees = {}  # ставки плати платформи на цей звіт (один запит на замовника)
        # prefetch_related з iterator працює шматками (chunk_size): рахунки підвантажуються пачкою
        for t in qs.iterator(chunk_size=CHUNK):
            code, paid_at = billing.status(t)
            if code == billing.NOT_NEEDED or (payments and code not in payments):
                continue
            o = t.allocation.order
            as_customer = o.customer_id in ids
            if t.allocation.own_fleet:  # власний транспорт: рядок без сум
                yield [
                    t.ttn_number, t.date, o.number, "замовник", "Свій транспорт", t.get_status_display(),
                    t.unloaded_t if t.unloaded_t is not None else t.planned_t, t.unloaded_t is not None,
                    "", "", "", "", "", "", "", "", None, billing.status_display(t, code), None, "", "", "", "",
                    "так",
                ]
                continue
            a = billing.amounts(t, fees)
            payment = billing.payment_of(t)
            kinds = visible_kinds(t, ids)
            numbers = ", ".join(i.number for i in sorted(t.invoices.all(), key=lambda i: i.kind != Invoice.Kind.FREIGHT)
                                if i.kind in kinds)
            bill_line = freight_bills.active_line(t)  # рахунок на фрахт з вибраних ТТН
            if bill_line is not None:
                numbers = ", ".join(x for x in (bill_line.bill.invoice_number, numbers) if x)
            yield [
                t.ttn_number, t.date, o.number, "замовник" if as_customer else "перевізник",
                t.allocation.carrier if as_customer else o.customer, t.get_status_display(),
                a["weight_t"], a["final"], t.allocation.rate, o.rate_suffix, a["freight"],
                fee_rate(a) if as_customer else "", a["commission"] if as_customer else "",
                a["total"] if as_customer else "", a["idle"],
                payment.reserved_amount if payment and as_customer else "",  # перевізнику — лише стан і дата
                payment.reserved_at if payment else None, billing.status_display(t, code), paid_at, numbers,
                billing.frozen(t) if code == billing.DISPUTE else "",
                a["redirect"], payment.redirect_reserved if payment else "",  # переадресація: доплата
                "",  # власний транспорт
            ]

    return Export("finansy", [Sheet("Фінанси", cols, rows())])


# --- Рахунки --------------------------------------------------------------------------------------

def invoices_report(request) -> Export:
    """Рахунки, де компанія — виставник або платник (як у картці рейсу)."""
    user = request.user
    access.require(user, perm.MONEY)
    ids = access.company_ids(user)
    params = request.query_params
    qs = Invoice.objects.filter(Q(issuer_id__in=ids) | Q(payer_id__in=ids))
    kinds = [k for k in (params.get("kind") or "").split(",") if k]
    if set(kinds) - set(Invoice.Kind.values):
        raise ValidationError({"detail": "Невідомий вид рахунку."})
    if kinds:
        qs = qs.filter(kind__in=kinds)
    date_from, date_to = _date(params, "date_from"), _date(params, "date_to")
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    statuses = [s for s in (params.get("status") or "").split(",") if s]
    if statuses:  # статус рейсу, як в інших звітах
        if set(statuses) - set(Trip.Status.values):
            raise ValidationError({"detail": "Невідомий статус рейсу."})
        qs = qs.filter(trip__status__in=statuses)
    q = " ".join((params.get("q") or "").split())[:100]
    if q:
        cond = Q(number__icontains=q) | Q(trip__ttn_number__icontains=q) | Q(payer__name__icontains=q) \
            | Q(issuer__name__icontains=q)
        if q.isdigit():
            cond |= Q(trip__allocation__order__number=int(q))
        qs = qs.filter(cond)
    qs = qs.select_related("issuer", "payer", "trip__allocation__order").order_by("-date", "-id")
    cols = [
        Col("Номер", width=16), Col("Дата", DATE), Col("Вид", width=28), Col("Виставник", width=28),
        Col("ЄДРПОУ виставника", width=12), Col("Платник", width=28), Col("ЄДРПОУ платника", width=12),
        Col("ТТН", width=16), Col("Замовлення", INT), Col("Сума, грн", UAH), Col("у т. ч. ПДВ, грн", UAH),
        Col("Без ПДВ, грн", UAH), Col("Платник ПДВ", width=9),
        # переадресація: доплата — частина суми рахунку на фрахт
        Col("у т. ч. доплата за зміну маршруту, грн", UAH),
    ]

    def rows():
        for i in qs.iterator(chunk_size=CHUNK):
            # Назви й коди — зі знімка реквізитів у рахунку (як у документі рахунку)
            issuer, payer = i.issuer_details or {}, i.payer_details or {}
            yield [
                i.number, i.date, i.get_kind_display(),
                issuer.get("name") or (i.issuer if i.issuer_id else "Платформа «Шлях»"),
                issuer.get("code") or (i.issuer.code if i.issuer_id else ""),
                payer.get("name") or i.payer, payer.get("code") or i.payer.code, i.trip.ttn_number,
                i.trip.allocation.order.number, i.total, i.vat, i.total - i.vat, i.vat_payer,
                i.redirect_total,  # переадресація: доплата
            ]
        # рахунки на фрахт з вибраних ТТН (billing/freight_bills.py): один рядок на документ, ТТН — переліком
        if kinds and Invoice.Kind.FREIGHT not in kinds:
            return
        bills = FreightBill.objects.filter(Q(carrier_id__in=ids) | Q(customer_id__in=ids)).exclude(
            state=FreightBill.State.CANCELLED)
        if date_from:
            bills = bills.filter(date__gte=date_from)
        if date_to:
            bills = bills.filter(date__lte=date_to)
        if statuses:
            bills = bills.filter(lines__trip__status__in=statuses)
        if q:
            cond = Q(invoice_number__icontains=q) | Q(act_number__icontains=q) | Q(lines__ttn_number__icontains=q) \
                | Q(customer__name__icontains=q) | Q(carrier__name__icontains=q)
            if q.isdigit():
                cond |= Q(lines__order_number=int(q))
            bills = bills.filter(cond)
        for b in bills.distinct().select_related("carrier", "customer").prefetch_related("lines").order_by("-date", "-id"):
            issuer, payer = b.issuer_details or {}, b.payer_details or {}
            lns = list(b.lines.all())
            orders = sorted({ln.order_number for ln in lns})
            yield [
                b.invoice_number, b.date, f"Рахунок на фрахт (акт № {b.act_number})",
                issuer.get("name") or b.carrier, issuer.get("code") or b.carrier.code,
                payer.get("name") or b.customer, payer.get("code") or b.customer.code,
                ", ".join(ln.ttn_number for ln in lns), orders[0] if len(orders) == 1 else None,
                b.total, b.vat, b.total - b.vat, b.vat_payer, b.redirect_total,
            ]

    return Export("rakhunky", [Sheet("Рахунки", cols, rows())])


# --- Замовлення -----------------------------------------------------------------------------------

ROLE_LABEL = {access.CUSTOMER: "замовник", access.CARRIER: "перевізник",
              access.SHIPPER: "відправник", access.CONSIGNEE: "одержувач"}


def orders_report(request) -> Export:
    """Як список «Замовлення»: замовник — свої, перевізник — де має частину, відправник і
    одержувач — де вказані. Перевізник бачить лише свої частини (договори-заявки)."""
    user = request.user
    params = request.query_params
    _check_common(params, Order.Status.values)
    base = Order.objects.filter(pk__in=access.orders(user).values("pk"))
    qs = filters.filter_orders(base, params, user).order_by("-number", "-id")
    ids = access.company_ids(user)
    money = _sees_money(user)
    cols = [
        Col("№", INT), Col("Статус", width=14), Col("Ваша роль", width=12), Col("Вантаж", width=20),
        Col("Вид вантажу", width=14), Col("Пакування", width=12), Col("Звідки", width=24),
        Col("Адреса завантаження", width=30), Col("Куди", width=24), Col("Адреса вивантаження", width=30),
        Col("Замовник", width=24), Col("Вантажовідправник", width=24), Col("Вантажоодержувач", width=24),
        Col("Завантаження з", DATE), Col("Завантаження по", DATE), Col("Обсяг, т", TONNES),
        Col("На рейс, т", TONNES), Col("Рейсів за планом", INT), Col("Рейсів за договорами", INT),
        Col("Доставлено, т", TONNES), Col("Доставлено рейсів", INT), Col("Рейсів у роботі", INT),
        Col("Виконання, %", INT), Col("Перевізники", width=28), Col("Тип кузова", width=12),
        Col("Температура", width=10), Col("Відстань, км", INT), Col("Ставка", width=10),
        Col("Застраховано", width=9), Col("Створено", DATETIME),
    ]
    if money:
        cols += [Col("Бюджет, грн", UAH), Col("Ставка за договором, грн", UAH)]

    related = ("customer", "shipper", "consignee", "loading_point", "unloading_point", "cargo_type")

    def rows():
        for block in _id_blocks(qs):
            orders = list(Order.objects.filter(pk__in=block).select_related(*related)
                          .prefetch_related(bulk.ALLOCATIONS).order_by("-number", "-id"))
            ctx = bulk.orders_context(user, orders)
            for o in orders:
                roles = access.roles_in_order(user, o)
                allocs = list(o.allocations.all())
                visible = allocs if roles & bulk.SITE_SIDE else [a for a in allocs if a.carrier_id in ids]
                p = bulk.order_progress_from(o, ctx["progress"].get(o.id))
                row = [
                    o.number, o.get_status_display(),
                    ", ".join(ROLE_LABEL[r] for r in (access.CUSTOMER, access.CARRIER, access.SHIPPER,
                                                       access.CONSIGNEE) if r in roles),
                    o.cargo_name, o.cargo_type.name, o.packaging, o.loading_point.name, o.loading_point.address,
                    o.unloading_point.name, o.unloading_point.address, o.customer, o.shipper, o.consignee,
                    o.date_from, o.date_to, o.total_t, o.trip_t, o.planned_trips, sum(a.trips for a in visible),
                    p["delivered_t"], p["delivered_trips"], p["active_trips"], p["percent"],
                    ", ".join(a.carrier_label for a in visible), o.get_body_display(), o.temperature,
                    o.distance_km, o.get_rate_unit_display(), o.insured, o.created_at,
                ]
                if money:
                    budget = o.budget_rate if access.CUSTOMER in roles else None
                    # Ставка: замовнику — якщо в усіх договорах однакова; перевізнику — своя
                    rates = {a.rate for a in visible} if roles & {access.CUSTOMER, access.CARRIER} else set()
                    row += [budget, rates.pop() if len(rates) == 1 else None]
                yield row

    return Export("zamovlennia", [Sheet("Замовлення", cols, rows())])


# --- Автопарк -------------------------------------------------------------------------------------

def fleet_report(request) -> Export:
    """Автопарк перевізника: лише свій (access.py), без сканів. Телефон і посвідчення водія — це
    дані власного працівника перевізника, інші компанії цей реєстр не отримують."""
    user = request.user
    if not access.companies(user).filter(is_carrier=True).exists():
        raise PermissionDenied("Автопарк ведуть лише компанії з роллю «перевізник».")
    today = timezone.localdate()
    tractors = access.tractors(user).order_by("plate")
    trailers = access.trailers(user).order_by("plate")
    drivers = access.drivers(user).select_related("app_access").order_by("last_name", "first_name", "id")
    assignments = access.driver_assignments(user).select_related("tractor", "driver").order_by("-date_from", "-id")
    couplings = access.trailer_couplings(user).select_related("tractor", "trailer").order_by("-date_from", "-id")
    driver_today = {a.tractor_id: a.driver.full_name for a in assignments.filter(active_on(today))}
    trailer_today = {c.tractor_id: c.trailer.plate for c in couplings.filter(active_on(today))}

    vehicle_cols = [Col("Свідоцтво про реєстрацію", width=16), Col("Право", width=10),
                    Col("Документ права", width=24), Col("Право діє до", DATE), Col("В роботі", width=8)]

    def vehicle_tail(v):
        return [v.reg_cert_number, v.get_ownership_display(), v.ownership_doc, v.ownership_valid_to, v.is_active]

    def tractor_rows():
        for v in tractors.iterator(chunk_size=CHUNK):
            yield [v.plate, v.make_model, v.year, v.vin, driver_today.get(v.id, ""), trailer_today.get(v.id, ""),
                   *vehicle_tail(v)]

    def trailer_rows():
        for v in trailers.iterator(chunk_size=CHUNK):
            yield [v.plate, v.make_model, v.year, v.get_kind_display(), v.get_body_display(), v.capacity_t,
                   v.volume_m3, v.vin, *vehicle_tail(v)]

    def driver_rows():
        for d in drivers.iterator(chunk_size=CHUNK):
            acc = getattr(d, "app_access", None)
            app = "немає" if acc is None else ("діє" if acc.is_active else "вимкнено")
            yield [d.full_name, d.phone, d.license_number, d.license_categories, d.license_valid_to,
                   d.medical_valid_to, d.is_active, app, acc.last_seen_at if acc else None]

    def link_rows(qs, other):
        for x in qs.iterator(chunk_size=CHUNK):
            active = x.date_from <= today and (x.date_to is None or x.date_to >= today)
            yield [x.tractor.plate, other(x), x.date_from, x.date_to, active, x.note]

    return Export("avtopark", [
        Sheet("Тягачі", [Col("Держномер", width=11), Col("Марка й модель", width=20), Col("Рік", INT),
                         Col("VIN", width=19), Col("Водій сьогодні", width=24), Col("Причіп сьогодні", width=12),
                         *vehicle_cols], tractor_rows(), key="tractors"),
        Sheet("Причепи", [Col("Держномер", width=11), Col("Марка й модель", width=20), Col("Рік", INT),
                          Col("Вид", width=12), Col("Тип кузова", width=12), Col("Вантажопідйомність, т", TONNES),
                          Col("Об'єм, м³", DECIMAL), Col("VIN / заводський номер", width=19),
                          *vehicle_cols], trailer_rows(), key="trailers"),
        Sheet("Водії", [Col("ПІБ", width=28), Col("Телефон", width=14), Col("Посвідчення №", width=14),
                        Col("Категорії", width=10), Col("Посвідчення дійсне до", DATE),
                        Col("Медична довідка до", DATE), Col("Працює", width=8),
                        Col("Доступ до застосунку", width=10), Col("Востаннє заходив", DATETIME)],
              driver_rows(), key="drivers"),
        Sheet("Водій — тягач", [Col("Тягач", width=11), Col("Водій", width=28), Col("З", DATE),
                                Col("По (порожньо — досі)", DATE), Col("Діє сьогодні", width=8),
                                Col("Примітка", width=30)],
              link_rows(assignments, lambda x: x.driver.full_name), key="assignments"),
        Sheet("Причіп — тягач", [Col("Тягач", width=11), Col("Причіп", width=11), Col("З", DATE),
                                 Col("По (порожньо — досі)", DATE), Col("Діє сьогодні", width=8),
                                 Col("Примітка", width=30)],
              link_rows(couplings, lambda x: x.trailer.plate), key="couplings"),
    ])


# --- Контрагенти ----------------------------------------------------------------------------------

def counterparties_report(request) -> Export:
    """Як екран «Контрагенти»: ті самі компанії, пошук і вкладка ролі; лише реквізити для партнера
    (назва, код, адреса, телефон, e-mail, акредитація), без IBAN і банку."""
    params = request.query_params
    if params.get("role") and filters.role(params) is None:
        raise ValidationError({"detail": "Невідома роль: customer, carrier, shipper або consignee."})
    links, _, qs = filtered_counterparties(request.user, params)
    cols = [
        Col("Назва", width=32), Col("ЄДРПОУ / РНОКПП", width=12), Col("Ким є для нас", width=24),
        Col("Телефон", width=14), Col("E-mail", width=24), Col("Юридична адреса", width=36),
        Col("Акредитація", width=14), Col("Спільних замовлень", INT), Col("Спільних рейсів", INT),
        Col("Останній рейс", DATE), Col("Рейтинг перевізника", DECIMAL), Col("Відгуків", INT),
    ]

    def rows():
        companies = list(qs)
        rated = bulk.ratings(c.id for c in companies if c.is_carrier)
        for c in companies:
            link = links[c.id]
            rating = rated.get(c.id) if c.is_carrier else None
            yield [
                str(c), c.code, ", ".join(PARTY_ROLE_LABEL[r] for r in PARTY_ROLE_ORDER if r in link.roles),
                c.phone, c.email, c.legal_address, c.get_accreditation_display(), len(link.orders),
                len(link.trips), link.last_trip, rating["average"] if rating else None,
                rating["count"] if rating else None,
            ]

    return Export("kontrahenty", [Sheet("Контрагенти", cols, rows())])


# --- Точки ----------------------------------------------------------------------------------------

def _flow_text(p, side: str) -> str:
    """Два потоки черги: «Слоти, запис обов'язковий, 6 маш./год; Пн–Пт 08:00–20:00» або «немає»."""
    from queues import services as queue_services

    if not queue_services.flow_enabled(p, side):
        return "немає"
    f = queue_services.flow(p, side)
    parts = [f.get_queue_mode_display()]
    if f.queue_mode == "slots" and f.queue_required:
        parts.append("запис обов'язковий")
    if f.throughput_per_hour:
        parts.append(f"{f.throughput_per_hour} маш./год")
    return ", ".join(parts) + f"; {f.hours}"


def points_report(request) -> Export:
    """«Мої точки»: склади, елеватори, токи моєї компанії з графіком роботи, чергою потоків і контактом."""
    qs = access.points(request.user).prefetch_related("queue_flows").order_by("name", "id")
    cols = [
        Col("Назва", width=28), Col("Тип", width=12), Col("Призначення", width=16), Col("Адреса", width=40),
        Col("Широта", DECIMAL), Col("Довгота", DECIMAL), Col("Години роботи", width=20), Col("Рамп / постів", INT),
        Col("Є ваги", width=7), Col("Ваги до, т", INT), Col("Контактна особа", width=22), Col("Телефон", width=14),
        Col("Черга: приймання", width=30), Col("Черга: відвантаження", width=30),  # два потоки черги
        Col("Працює", width=8), Col("Як заїхати", width=30),
    ]

    def rows():
        for p in qs.iterator(chunk_size=CHUNK):
            yield [p.name, p.get_kind_display(), p.get_use_display(), p.address, p.lat, p.lng, p.hours, p.ramps,
                   p.has_scales, p.scales_max_t, p.contact_name, p.contact_phone,
                   _flow_text(p, "unloading"), _flow_text(p, "loading"), p.is_active,
                   p.entrance_note]

    return Export("tochky", [Sheet("Точки", cols, rows())])


REPORTS = {
    "trips": trips_report, "finance": finance_report, "invoices": invoices_report, "orders": orders_report,
    "fleet": fleet_report, "counterparties": counterparties_report, "points": points_report,
}
# черга: вкладки екрана черги складу (хвиля 2, queue_views.py)
from .queue_views import queue_report  # noqa: E402
REPORTS["queue"] = queue_report

# переадресація: реєстр запитів на зміну рейсу (api/change_report.py)
from .change_report import changes_report  # noqa: E402

REPORTS["changes"] = changes_report

# компенсації (задача 2.7): реєстр претензій і актів — у api/compensation_views.py
from .compensation_views import compensations_report  # noqa: E402

REPORTS["compensations"] = compensations_report


class ReportView(APIView):
    """GET /api/reports/<вид>/ — файл .xlsx (типово) або .csv (?format=csv).

    Параметр format тут означає формат файлу, а не відповіді API: вибір відповіді DRF вимкнено,
    помилки (400, 403) завжди приходять як JSON із поясненням."""

    renderer_classes = [JSONRenderer]

    def perform_content_negotiation(self, request, force=False):
        renderer = JSONRenderer()
        return renderer, renderer.media_type

    def get(self, request, kind):
        build = REPORTS.get(kind)
        if build is None:
            raise Http404
        return export.response(build(request), request.query_params)


report = ReportView.as_view()

# дашборди (хвиля 5): таблиці й графіки аналітики — api/analytics.py
from .analytics import analytics_report  # noqa: E402

REPORTS["analytics"] = analytics_report

# реєстр ТТН (хвиля 5): ті самі рядки й фільтри, що на сторінці «Реєстр ТТН» (api/ttn_views.py)
from .ttn_views import ttn_report  # noqa: E402

REPORTS["ttn"] = ttn_report

# коригування рахунків (хвиля 6): реєстр коригувань до рахунків — api/correction_views.py
from .correction_views import corrections_report  # noqa: E402

REPORTS["corrections"] = corrections_report

# місячний акт платформи й акт звірки — api/statement_views.py
from .statement_views import platform_acts_report, reconciliation_report  # noqa: E402

REPORTS["platform_acts"] = platform_acts_report
REPORTS["reconciliation"] = reconciliation_report

# рахунок і акт на фрахт з вибраних ТТН — api/freight_bill_views.py
from .freight_bill_views import freight_bills_report  # noqa: E402

REPORTS["freight_bills"] = freight_bills_report
