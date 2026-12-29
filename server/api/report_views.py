"""Звіти CSV для бухгалтерії й логістів (агент 1, хвиля В): рейси, фінанси, рахунки.

Формат — щоб Excel українською відкривав файл подвійним кліком без майстра імпорту:
UTF-8 з BOM, роздільник «;», десяткова кома, дати ДД.ММ.РРРР.

Доступ — лише свої дані (api/access.py): ті самі рейси, що в списку рейсів, ті самі рахунки, що в
картці рейсу. Суми (ставка, фрахт, простій у грн) — лише тим, хто бачить ціну фрахту в картці рейсу
(замовник — усі, перевізник — свої); комісію — лише замовник. Файл віддається потоково: великий
звіт не збирається в пам'яті сервера.

Фільтри (параметри адреси): status — статуси рейсу через кому; date_from, date_to — дата рейсу
(для рахунків — дата рахунку), РРРР-ММ-ДД; q — пошук (ТТН, номер авто, водій, вантаж, перевізник,
№ замовлення). Фінанси: payment — стан оплати (awaiting, reserved, dispute, paid, refund). Рейси: dispute=1 — лише
зі спором (позначка рейсу), incident=1 — з позначкою «Інцидент».
Рахунки: kind — freight або commission.
"""

import csv
import datetime
from decimal import Decimal

from django.db.models import Q
from django.http import Http404, StreamingHttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError

from billing import services as billing
from billing.invoices import visible_kinds
from billing.models import Invoice
from companies import roles as perm
from trips.models import Trip
from trips.services import idle_time

from . import access, filters

BOM = "\ufeff"
CHUNK = 500


# --- Формат клітинок ----------------------------------------------------------------------------

def cell(value) -> str:
    """Значення клітинки для Excel українською."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "так" if value else "ні"
    if isinstance(value, (Decimal, int, float)):
        text = f"{value:f}" if isinstance(value, Decimal) else str(value)
        return text.replace(".", ",")
    if isinstance(value, datetime.datetime):
        return timezone.localtime(value).strftime("%d.%m.%Y %H:%M")
    if isinstance(value, datetime.date):
        return value.strftime("%d.%m.%Y")
    text = " ".join(str(value).split())
    # Текст, що починається з =, +, -, @, Excel сприйме як формулу: назва компанії чи коментар
    # не мають виконуватися. Апостроф на початку Excel показує як звичайний текст.
    if text[:1] in ("=", "+", "-", "@"):
        text = "'" + text
    return text


class _Echo:
    """«Файл», що лише повертає записаний рядок: csv.writer пише, ми віддаємо частинами."""

    def write(self, value):
        return value


def _stream(header: list[str], rows):
    writer = csv.writer(_Echo(), delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    yield BOM + writer.writerow(header)
    for row in rows:
        yield writer.writerow([cell(v) for v in row])


def _response(name: str, header: list[str], rows) -> StreamingHttpResponse:
    response = StreamingHttpResponse(_stream(header, rows), content_type="text/csv; charset=utf-8")
    filename = f"shliakh-{name}-{timezone.localdate():%Y-%m-%d}.csv"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"  # фінансові дані не кешуємо
    return response


# --- Фільтри --------------------------------------------------------------------------------------
# Рядки — рівно ті самі, що в списку рейсів кабінету (api/filters.py): той самий пошук, дати, роль.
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


def filter_trips(qs, params, user=None):
    """Рейси за статусом, періодом (дата рейсу), пошуком і роллю — спільною функцією списків."""
    unknown = set(filters.statuses(params)) - set(Trip.Status.values)
    if unknown:
        raise ValidationError({"detail": f"Невідомий статус рейсу: {', '.join(sorted(unknown))}."})
    _date(params, "date_from")
    _date(params, "date_to")
    return filters.filter_trips(qs, params, user)


TRIP_RELATED = (
    "allocation__carrier", "allocation__order__customer", "allocation__order__shipper",
    "allocation__order__consignee", "allocation__order__loading_point", "allocation__order__unloading_point",
    "tractor", "trailer", "driver", "payment",
)


# --- Звіти ----------------------------------------------------------------------------------------

def _sees_money(user) -> bool:
    """Чи є в користувача взагалі доступ до сум: лише замовник і перевізник, і лише посади, що бачать
    суми (диспетчер — ні, рішення 28.12.2026)."""
    return access.sees_money(user) and \
        access.companies(user).filter(Q(is_customer=True) | Q(is_carrier=True)).exists()


def trips_report(request):
    user = request.user
    qs = filter_trips(access.trips(user), request.query_params, user).select_related(*TRIP_RELATED)
    qs = qs.order_by("-date", "ttn_number")
    money = _sees_money(user)
    header = [
        "ТТН", "Дата", "Замовлення", "Вантаж", "Звідки", "Куди", "Тягач", "Причіп", "Водій",
        "Перевізник", "Замовник", "Вантажовідправник", "Вантажоодержувач",
        "План, т", "Завантажено, т", "Вивантажено, т", "Недостача, т",
        "Простій понад норму на завантаженні, год", "Простій понад норму на вивантаженні, год", "Статус",
        "Відкритих спорів", "Інцидент з",
    ]
    if money:
        header += ["Ставка, грн", "Одиниця ставки", "Фрахт, грн", "Простій на завантаженні, грн",
                   "Простій на вивантаженні, грн", "Простій разом, грн"]

    def rows():
        for t in qs.iterator(chunk_size=CHUNK):
            o = t.allocation.order
            idle = idle_time(t)
            row = [
                t.ttn_number, t.date, o.number, o.cargo_name, o.loading_point.name, o.unloading_point.name,
                t.tractor.plate, t.trailer.plate if t.trailer_id else "", t.driver.full_name if t.driver_id else "",
                t.allocation.carrier, o.customer, o.shipper, o.consignee,
                t.planned_t, t.loaded_t, t.unloaded_t, t.shortage_t,
                idle["loading"]["over_hours"], idle["unloading"]["over_hours"], t.get_status_display(),
                t.open_disputes, t.incident_since,
            ]
            if money:
                if access.sees_freight_price(user, o, t.allocation):
                    a = billing.amounts(t)
                    row += [t.allocation.rate, o.rate_suffix, a["freight"], idle["loading"]["amount"],
                            idle["unloading"]["amount"], idle["amount"]]
                else:
                    row += [""] * 6
            yield row

    return _response("reisy", header, rows())


def finance_report(request):
    """Як екран «Фінанси»: рейси, де компанія — замовник (з комісією) або перевізник (без неї)."""
    user = request.user
    access.require(user, perm.MONEY)
    ids = access.company_ids(user)
    qs = Trip.objects.filter(Q(allocation__order__customer_id__in=ids) | Q(allocation__carrier_id__in=ids))
    qs = filter_trips(qs, request.query_params, request.user).select_related(*TRIP_RELATED)
    qs = qs.prefetch_related("invoices").order_by("-date", "ttn_number")
    payments = [s for s in (request.query_params.get("payment") or "").split(",") if s]
    if set(payments) - set(billing.STATUS_DISPLAY):
        raise ValidationError({"detail": "Невідомий стан оплати."})
    header = [
        "ТТН", "Дата", "Замовлення", "Роль", "Контрагент", "Статус рейсу", "Вага, т", "За фактичною вагою",
        "Ставка, грн", "Одиниця ставки", "Фрахт, грн", "Комісія, %", "Комісія, грн", "До сплати (фрахт і комісія), грн",
        "Простій понад норму, грн", "Зарезервовано, грн", "Дата резерву", "Стан оплати", "Дата виплати", "Рахунки",
        "Заморожено за спором, грн",
    ]

    def rows():
        for t in qs.iterator(chunk_size=CHUNK):
            code, paid_at = billing.status(t)
            if code == billing.NOT_NEEDED or (payments and code not in payments):
                continue
            o = t.allocation.order
            as_customer = o.customer_id in ids
            a = billing.amounts(t)
            payment = billing.payment_of(t)
            kinds = visible_kinds(t, ids)
            numbers = ", ".join(i.number for i in sorted(t.invoices.all(), key=lambda i: i.kind != Invoice.Kind.FREIGHT)
                                if i.kind in kinds)
            yield [
                t.ttn_number, t.date, o.number, "замовник" if as_customer else "перевізник",
                t.allocation.carrier if as_customer else o.customer, t.get_status_display(),
                a["weight_t"], a["final"], t.allocation.rate, o.rate_suffix, a["freight"],
                a["percent"] if as_customer else "", a["commission"] if as_customer else "",
                a["total"] if as_customer else "", a["idle"],
                payment.reserved_amount if payment and as_customer else "",  # перевізнику — лише стан і дата
                payment.reserved_at if payment else None, billing.status_display(t, code), paid_at, numbers,
                billing.frozen(t) if code == billing.DISPUTE else "",
            ]

    return _response("finansy", header, rows())


def invoices_report(request):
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
    header = [
        "Номер", "Дата", "Вид", "Виставник", "ЄДРПОУ виставника", "Платник", "ЄДРПОУ платника",
        "ТТН", "Замовлення", "Сума, грн", "у т. ч. ПДВ, грн", "Без ПДВ, грн", "Платник ПДВ",
    ]

    def rows():
        for i in qs.iterator(chunk_size=CHUNK):
            # Назви й коди — зі знімка реквізитів у рахунку (як у документі рахунку)
            issuer, payer = i.issuer_details or {}, i.payer_details or {}
            yield [
                i.number, i.date, i.get_kind_display(),
                issuer.get("name") or (i.issuer if i.issuer_id else "Платформа «Шлях»"),
                issuer.get("code") or (i.issuer.code if i.issuer_id else ""),
                payer.get("name") or i.payer, payer.get("code") or i.payer.code, i.trip.ttn_number, i.trip.allocation.order.number,
                i.total, i.vat, i.total - i.vat, i.vat_payer,
            ]

    return _response("rakhunky", header, rows())


REPORTS = {"trips": trips_report, "finance": finance_report, "invoices": invoices_report}


@api_view(["GET"])
def report(request, kind):
    view = REPORTS.get(kind)
    if view is None:
        raise Http404
    return view(request)
