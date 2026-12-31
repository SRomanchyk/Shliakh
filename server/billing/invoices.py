"""Рахунки за рейсом: на фрахт (перевізник → замовник) і на комісію платформи (платформа → замовник).

Рахунок виставляється один раз, коли рейс доставлено: тоді відома фактична вага, і сума
більше не зміниться. Номер послідовний у межах виставника й року (для платформи — свій ряд).

Сума рахунку на фрахт = фрахт (той самий, що в резерві) + простій понад норму окремими рядками
для завантаження й вивантаження — у кожної точки своя норма й ставка (при доставці обидва простої
вже відомі). Простій у резерв не входить — замовник доплачує його
понад резерв; комісія платформи на простій не нараховується. Ставки договору вже включають ПДВ,
якщо виставник — платник ПДВ; ПДВ виділяється з суми (20/120).

Переадресація: доплата — погоджена доплата за зміну маршруту й простій на попередній точці теж
окремими рядками рахунку на фрахт (redirect_lines), з ПДВ, як фрахт; плата платформи від них не
нараховується. Рахунку-доповнення не треба: маршрут змінюється лише до доставки, а рахунок виставляється
після неї, тож на момент виставлення всі доплати рейсу вже відомі.

Реквізити платформи — налаштування (змінні середовища), див. PLATFORM_FIELDS. Реквізити обох сторін
фіксуються знімком у рахунку при виставленні (snapshot_requisites) і далі не змінюються.
"""

import os
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from integrations import outbox as integration_outbox  # інтеграції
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


SNAPSHOT_FIELDS = ("name", "code", "vat_number", "address", "iban", "bank", "vat_payer")


def _snapshot(requisites: dict) -> dict:
    return {f: requisites.get(f, "") for f in SNAPSHOT_FIELDS}


def snapshot_requisites(issuer, payer) -> dict:
    """Знімок реквізитів сторін для нового рахунку: виставник (компанія або платформа) і платник."""
    return {
        "issuer_details": _snapshot(company_requisites(issuer) if issuer is not None else platform_requisites()),
        "payer_details": _snapshot(company_requisites(payer)),
    }


def _from_snapshot(details: dict, required: tuple) -> dict:
    data = {f: details.get(f, "") for f in SNAPSHOT_FIELDS}
    data["vat_payer"] = bool(details.get("vat_payer"))
    data["configured"] = all(data[f] for f in required)
    return data


def invoice_requisites(invoice: Invoice) -> tuple[dict, dict]:
    """Реквізити виставника й платника для документа — зі знімка в рахунку.

    Якщо в момент виставлення реквізитів виставника бракувало (не вказано IBAN чи банк, платформа
    не налаштована), рахунок ще не можна було сплатити: тоді беремо поточні реквізити й, коли вони
    вже повні, фіксуємо їх у рахунку один раз. Повний знімок більше ніколи не змінюється."""
    issuer_required = PLATFORM_REQUIRED if invoice.issuer_id is None else ("iban", "bank")
    issuer = _from_snapshot(invoice.issuer_details or {}, issuer_required)
    payer = _from_snapshot(invoice.payer_details or {}, ())
    if not invoice.payer_details:
        payer = company_requisites(invoice.payer)
    if not issuer["configured"]:
        current = company_requisites(invoice.issuer) if invoice.issuer_id else platform_requisites()
        if current["configured"]:
            Invoice.objects.filter(pk=invoice.pk).update(issuer_details=_snapshot(current))
            invoice.issuer_details = _snapshot(current)
            issuer = current
        elif not invoice.issuer_details:
            issuer = current
    return issuer, payer


def vat_of(total: Decimal, vat_payer: bool) -> Decimal:
    """ПДВ, що міститься в сумі з ПДВ: total × 20 / 120."""
    if not vat_payer:
        return Decimal("0.00")
    return services.money(total * VAT_RATE / (100 + VAT_RATE))


def can_issue(trip: Trip) -> bool:
    """Рахунки виставляються на доставлений рейс (фактична вага відома). Свій транспорт — без рахунків."""
    return trip.status == Trip.Status.DELIVERED and trip.delivered_at is not None and not trip.allocation.own_fleet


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
                invoice = Invoice.objects.create(
                    trip=trip, kind=kind, issuer=issuer, payer=payer, year=date.year, seq=seq,
                    number=f"{seq}/{date:%y}", date=date, **snapshot_requisites(issuer, payer), **fields,
                )
                integration_outbox.invoice_event(invoice)  # інтеграції: «рахунок виставлено»
                return invoice
        except IntegrityError:
            existing = Invoice.objects.filter(trip=trip, kind=kind).first()
            if existing:  # рахунок уже виставив паралельний запит
                return existing
    raise IntegrityError("Не вдалося підібрати номер рахунку, спробуйте ще раз.")


def _hours(h: Decimal) -> str:
    return num(h).replace(".", ",")


IDLE_POINTS = (("loading", "idle_", "завантаженні"), ("unloading", "unloading_idle_", "вивантаженні"))


def idle_lines(trip: Trip) -> dict:
    """Рядки рахунку на фрахт: простій понад норму на завантаженні (поля idle_*) і на вивантаженні
    (поля unloading_idle_*) — у кожної точки своя норма й ставка. Рядок порожній (нулі), якщо простою
    на точці немає або ставка 0."""
    idle = idle_time(trip)
    result = {}
    for key, prefix, label in IDLE_POINTS:
        p = idle[key]
        if p["amount"]:
            description = (f"Простій понад норму на {label}: {_hours(p['over_hours'])} год "
                           f"(норма {_hours(p['free_hours'])} год безкоштовно), ТТН № {trip.ttn_number}")[:300]
            values = (description, p["over_hours"], p["rate"], p["amount"])
        else:
            values = ("", Decimal(0), Decimal(0), Decimal(0))
        result.update(zip((f"{prefix}{f}" for f in ("description", "hours", "price", "total")), values))
    return result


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
        idle = idle_lines(trip)
        idle_sum = idle["idle_total"] + idle["unloading_idle_total"]
        if order.rate_unit == Order.RateUnit.PER_T:
            # компенсації (ПС-14): кількість — вага, за якою рахується фрахт
            quantity, unit, price = a["freight_weight_t"], "т", trip.allocation.rate
        else:
            quantity, unit, price = Decimal(1), "рейс", trip.allocation.rate
        # переадресація: доплата — окремі рядки, з ПДВ так само, як фрахт
        redirect = _redirect_snapshot(trip)
        extra = idle_sum + redirect["redirect_total"]
        existing[Invoice.Kind.FREIGHT] = _create(
            trip, Invoice.Kind.FREIGHT, carrier, order.customer,
            description=(f"Послуги з перевезення вантажу «{order.cargo_name}» автомобільним транспортом "
                         f"за маршрутом {route}, {ttn}"
                         + (f", договір-заявка № {trip.allocation.contract_number}"
                            if trip.allocation.contract_number else ""))[:500],
            quantity=quantity, unit=unit, price=price, **idle, **redirect, total=a["freight"] + extra,
            vat=vat_of(a["freight"] + extra, carrier.is_vat_payer), vat_payer=carrier.is_vat_payer,
        )
    if Invoice.Kind.COMMISSION not in existing:
        vat_payer = platform_is_vat_payer()
        existing[Invoice.Kind.COMMISSION] = _create(
            trip, Invoice.Kind.COMMISSION, None, order.customer,
            **_platform_line(a, ttn, route), total=a["commission"],
            vat=vat_of(a["commission"], vat_payer), vat_payer=vat_payer,
        )
    # коригування рахунків (хвиля 6): акт коригування простою, підписаний ще до рахунку, — окремим коригуванням
    from .corrections import after_issue

    after_issue(trip)
    return list(existing.values())


def _redirect_snapshot(trip: Trip) -> dict:
    """Переадресація: доплата — рядки для збереження в рахунку (JSON: суми рядками)."""
    lines_ = services.redirect_lines(trip)
    total = sum((line["total"] for line in lines_), Decimal("0.00"))
    stored = [{"description": line["description"], "quantity": str(line["quantity"]), "unit": line["unit"],
               "price": str(line["price"]), "total": str(line["total"])} for line in lines_]
    return {"redirect_lines": stored, "redirect_total": total}


def _platform_line(a: dict, ttn: str, route: str) -> dict:
    """Рядок рахунку на послуги платформи: тонни × грн/т; у старих резервах — відсоток від фрахту."""
    if a["fee_per_t"] is None:
        return {"description": (f"Послуги платформи «Шлях» з організації угоди: комісія {num(a['percent'])} % "
                                f"від фрахту {a['freight']} грн за рейсом {ttn}, маршрут {route}")[:500],
                "quantity": Decimal(1), "unit": "послуга", "price": a["commission"]}
    free = " (пільговий тариф, 0 грн/т)" if not a["fee_per_t"] else ""
    return {"description": f"Послуги платформи «Шлях» з організації угоди за рейсом {ttn}, маршрут {route}{free}"[:500],
            "quantity": a["weight_t"] or Decimal(0), "unit": "т", "price": a["fee_per_t"]}


def visible_kinds(trip: Trip, company_ids: set[int]) -> list[str]:
    """Хто бачить рахунок: виставник і платник. Фрахт — перевізник і замовник; комісію — замовник
    (платформа бачить усе в адмінці)."""
    kinds = []
    if trip.allocation.own_fleet:  # власний транспорт: рахунків немає
        return kinds
    customer, carrier = trip.allocation.order.customer_id, trip.allocation.carrier_id
    if customer in company_ids or carrier in company_ids:
        kinds.append(Invoice.Kind.FREIGHT)
    if customer in company_ids:
        kinds.append(Invoice.Kind.COMMISSION)
    return kinds


def lines(invoice: Invoice) -> list[dict]:
    """Рядки рахунку: послуга (фрахт чи комісія) і, якщо є, простій понад норму на завантаженні
    й на вивантаженні."""
    first = invoice.total - invoice.idle_sum - (invoice.redirect_total or Decimal(0))  # переадресація: доплата
    result = [{"description": invoice.description, "quantity": invoice.quantity, "unit": invoice.unit,
               "price": invoice.price, "total": first}]
    for _, prefix, _ in IDLE_POINTS:
        if getattr(invoice, f"{prefix}total"):
            result.append({"description": getattr(invoice, f"{prefix}description"),
                           "quantity": getattr(invoice, f"{prefix}hours"), "unit": "год",
                           "price": getattr(invoice, f"{prefix}price"), "total": getattr(invoice, f"{prefix}total")})
    for line in invoice.redirect_lines or []:  # переадресація: доплата
        result.append({"description": line["description"], "quantity": Decimal(line["quantity"]),
                       "unit": line["unit"], "price": Decimal(line["price"]), "total": Decimal(line["total"])})
    return result


def document(invoice: Invoice) -> dict:
    """Усе для друкованої форми рахунку."""
    trip = invoice.trip
    issuer, payer = invoice_requisites(invoice)  # знімок на момент виставлення
    return {
        "id": invoice.id,
        "kind": invoice.kind,
        "kind_display": invoice.get_kind_display(),
        "number": invoice.number,
        "date": invoice.date,
        "issuer": issuer,
        "issuer_is_platform": invoice.issuer_id is None,
        "payer": payer,
        "trip": {"id": trip.id, "ttn_number": trip.ttn_number, "order_id": trip.allocation.order_id,
                 "order_number": trip.allocation.order.number},
        "contract_number": trip.allocation.contract_number,
        "description": invoice.description,
        "quantity": invoice.quantity,
        "unit": invoice.unit,
        "price": invoice.price,
        "lines": lines(invoice),
        "total": invoice.total,
        "idle_total": invoice.idle_sum,  # переадресація: доплата — для приміток під рахунком
        "redirect_total": invoice.redirect_total,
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
