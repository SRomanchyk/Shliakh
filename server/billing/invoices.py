"""Рахунки за рейсом: на фрахт (перевізник → замовник) і на комісію платформи (платформа → замовник).

Рахунок виставляється один раз, коли рейс доставлено: тоді відома фактична вага, і сума
більше не зміниться. Номер послідовний у межах виставника й року (для платформи — свій ряд).

Сума рахунку на фрахт = фрахт (той самий, що в резерві) + простій понад норму окремим рядком
(при доставці обидва простої вже відомі). Простій у резерв не входить — замовник доплачує його
понад резерв; комісія платформи на простій не нараховується. Ставки договору вже включають ПДВ,
якщо виставник — платник ПДВ; ПДВ виділяється з суми (20/120).

Реквізити платформи — налаштування (змінні середовища), див. PLATFORM_FIELDS.
"""

import os
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from orders.models import Order, num
from trips.models import Trip
from trips.services import idle_time

from . import services
from .models import Invoice
from .words import amount_in_words

VAT_RATE = Decimal("20")

# Реквізити платформи: змінна середовища (або налаштування Django з такою самою назвою) → поле
PLATFORM_FIELDS = {
    "PLATFORM_LEGAL_NAME": "name",
    "PLATFORM_CODE": "code",
    "PLATFORM_ADDRESS": "address",
    "PLATFORM_IBAN": "iban",
    "PLATFORM_BANK": "bank",
    "PLATFORM_VAT_NUMBER": "vat_number",
}
PLATFORM_REQUIRED = ("name", "code", "address", "iban", "bank")


def _setting(name: str) -> str:
    value = getattr(settings, name, None)
    if value in (None, ""):
        value = os.environ.get(name, "")
    return str(value).strip()


def platform_is_vat_payer() -> bool:
    return _setting("PLATFORM_VAT_PAYER").lower() in ("1", "true", "yes", "так")


def platform_requisites() -> dict:
    """Реквізити платформи для рахунку на комісію; configured=False — заповнено не все."""
    data = {field: _setting(env) for env, field in PLATFORM_FIELDS.items()}
    data["vat_payer"] = platform_is_vat_payer()
    data["configured"] = all(data[f] for f in PLATFORM_REQUIRED)
    return data


def company_requisites(company) -> dict:
    return {
        "name": str(company), "code": company.code, "address": company.legal_address,
        "iban": company.iban, "bank": company.bank_name, "vat_number": company.vat_number,
        "vat_payer": company.is_vat_payer, "configured": bool(company.iban and company.bank_name),
    }


def vat_of(total: Decimal, vat_payer: bool) -> Decimal:
    """ПДВ, що міститься в сумі з ПДВ: total × 20 / 120."""
    if not vat_payer:
        return Decimal("0.00")
    return services.money(total * VAT_RATE / (100 + VAT_RATE))


def can_issue(trip: Trip) -> bool:
    """Рахунки виставляються на доставлений рейс (фактична вага відома)."""
    return trip.status == Trip.Status.DELIVERED and trip.delivered_at is not None


def _next_seq(issuer, year: int) -> int:
    qs = Invoice.objects.filter(year=year)
    qs = qs.filter(issuer=issuer) if issuer is not None else qs.filter(issuer__isnull=True)
    return (qs.aggregate(m=Max("seq"))["m"] or 0) + 1


def _create(trip: Trip, kind: str, issuer, payer, **fields) -> Invoice:
    """Створює рахунок з наступним номером. Якщо два запити взяли той самий номер одночасно,
    другий отримує помилку унікальності й пробує наступний номер."""
    date = timezone.localdate(trip.delivered_at)
    for _ in range(5):
        seq = _next_seq(issuer, date.year)
        try:
            with transaction.atomic():
                return Invoice.objects.create(
                    trip=trip, kind=kind, issuer=issuer, payer=payer, year=date.year, seq=seq,
                    number=f"{seq}/{date:%y}", date=date, **fields,
                )
        except IntegrityError:
            existing = Invoice.objects.filter(trip=trip, kind=kind).first()
            if existing:  # рахунок уже виставив паралельний запит
                return existing
    raise IntegrityError("Не вдалося підібрати номер рахунку, спробуйте ще раз.")


def _hours(h: Decimal) -> str:
    return num(h).replace(".", ",")


def idle_line(trip: Trip) -> dict:
    """Другий рядок рахунку на фрахт: простій понад норму на завантаженні й вивантаженні.
    Порожній (нулі), якщо простою немає або ставка простою 0."""
    idle = idle_time(trip)
    if not idle["amount"]:
        return {"idle_description": "", "idle_hours": Decimal(0), "idle_price": Decimal(0),
                "idle_total": Decimal(0)}
    parts = [f"{label} {_hours(idle[key]['over_hours'])} год"
             for key, label in (("loading", "завантаження"), ("unloading", "вивантаження"))
             if idle[key]["over_hours"]]
    return {
        "idle_description": (f"Простій понад норму ({_hours(idle['free_hours'])} год безкоштовно на точці): "
                             f"{', '.join(parts)}, ТТН № {trip.ttn_number}")[:300],
        "idle_hours": idle["over_hours"], "idle_price": idle["rate"], "idle_total": idle["amount"],
    }


def issue_invoices(trip: Trip) -> list[Invoice]:
    """Виставляє обидва рахунки рейсу, якщо їх ще немає. Повторний виклик нічого не дублює."""
    if not can_issue(trip):
        return list(trip.invoices.all())
    existing = {i.kind: i for i in Invoice.objects.filter(trip=trip)}
    if len(existing) == 2:
        return list(existing.values())
    trip = Trip.objects.select_related("allocation__order__customer", "allocation__carrier").get(pk=trip.pk)
    order, carrier = trip.allocation.order, trip.allocation.carrier
    a = services.amounts(trip)
    route = f"{order.loading_point.name} — {order.unloading_point.name}"
    ttn = f"ТТН № {trip.ttn_number} від {trip.date:%d.%m.%Y}"

    if Invoice.Kind.FREIGHT not in existing:
        idle = idle_line(trip)
        if order.rate_unit == Order.RateUnit.PER_T:
            quantity, unit, price = a["weight_t"], "т", trip.allocation.rate
        else:
            quantity, unit, price = Decimal(1), "рейс", trip.allocation.rate
        existing[Invoice.Kind.FREIGHT] = _create(
            trip, Invoice.Kind.FREIGHT, carrier, order.customer,
            description=(f"Послуги з перевезення вантажу «{order.cargo_name}» автомобільним транспортом "
                         f"за маршрутом {route}, {ttn}"
                         + (f", договір-заявка № {trip.allocation.contract_number}"
                            if trip.allocation.contract_number else ""))[:500],
            quantity=quantity, unit=unit, price=price, **idle, total=a["freight"] + idle["idle_total"],
            vat=vat_of(a["freight"] + idle["idle_total"], carrier.is_vat_payer), vat_payer=carrier.is_vat_payer,
        )
    if Invoice.Kind.COMMISSION not in existing:
        vat_payer = platform_is_vat_payer()
        existing[Invoice.Kind.COMMISSION] = _create(
            trip, Invoice.Kind.COMMISSION, None, order.customer,
            description=(f"Послуги платформи «Шлях» з організації угоди: комісія {num(a['percent'])} % "
                         f"від фрахту {a['freight']} грн за рейсом {ttn}, маршрут {route}")[:500],
            quantity=Decimal(1), unit="послуга", price=a["commission"], total=a["commission"],
            vat=vat_of(a["commission"], vat_payer), vat_payer=vat_payer,
        )
    return list(existing.values())


def visible_kinds(trip: Trip, company_ids: set[int]) -> list[str]:
    """Хто бачить рахунок: виставник і платник. Фрахт — перевізник і замовник; комісію — замовник
    (платформа бачить усе в адмінці)."""
    kinds = []
    customer, carrier = trip.allocation.order.customer_id, trip.allocation.carrier_id
    if customer in company_ids or carrier in company_ids:
        kinds.append(Invoice.Kind.FREIGHT)
    if customer in company_ids:
        kinds.append(Invoice.Kind.COMMISSION)
    return kinds


def lines(invoice: Invoice) -> list[dict]:
    """Рядки рахунку: послуга (фрахт чи комісія) і, якщо є, простій понад норму."""
    first = invoice.total - invoice.idle_total
    result = [{"description": invoice.description, "quantity": invoice.quantity, "unit": invoice.unit,
               "price": invoice.price, "total": first}]
    if invoice.idle_total:
        result.append({"description": invoice.idle_description, "quantity": invoice.idle_hours, "unit": "год",
                       "price": invoice.idle_price, "total": invoice.idle_total})
    return result


def document(invoice: Invoice) -> dict:
    """Усе для друкованої форми рахунку."""
    trip = invoice.trip
    issuer = company_requisites(invoice.issuer) if invoice.issuer_id else platform_requisites()
    return {
        "id": invoice.id,
        "kind": invoice.kind,
        "kind_display": invoice.get_kind_display(),
        "number": invoice.number,
        "date": invoice.date,
        "issuer": issuer,
        "issuer_is_platform": invoice.issuer_id is None,
        "payer": company_requisites(invoice.payer),
        "trip": {"id": trip.id, "ttn_number": trip.ttn_number, "order_id": trip.allocation.order_id,
                 "order_number": trip.allocation.order.number},
        "contract_number": trip.allocation.contract_number,
        "description": invoice.description,
        "quantity": invoice.quantity,
        "unit": invoice.unit,
        "price": invoice.price,
        "lines": lines(invoice),
        "total": invoice.total,
        "vat": invoice.vat,
        "vat_payer": invoice.vat_payer,
        "total_in_words": amount_in_words(invoice.total),
        "vat_in_words": amount_in_words(invoice.vat) if invoice.vat_payer else "",
        "created_at": invoice.created_at,
    }


def brief(invoice: Invoice) -> dict:
    return {"id": invoice.id, "kind": invoice.kind, "kind_display": invoice.get_kind_display(),
            "number": invoice.number, "date": invoice.date, "total": invoice.total,
            "issuer": str(invoice.issuer) if invoice.issuer_id else "Платформа «Шлях»"}
