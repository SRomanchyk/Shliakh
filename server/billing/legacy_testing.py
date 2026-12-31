"""Лише для тестів: старий рахунок на фрахт за рейс (Invoice kind=freight), як його виставляли до 31.12.2026.

Нові такі рахунки більше не створюються (рахунок і акт на фрахт формує перевізник із вибраних ТТН —
billing/freight_bills.py), але в базі вони лишаються історичними документами: коригування, звірка, «Фінанси» й
друк мають і далі з ними працювати. Тести створюють такий рахунок цією функцією.
"""

from decimal import Decimal

from orders.models import Order
from trips.models import Trip

from . import services
from .invoices import _create, _redirect_snapshot, idle_lines, vat_of
from .models import Invoice


def issue_legacy_freight_invoice(trip: Trip) -> Invoice:
    trip = Trip.objects.select_related("allocation__order__customer", "allocation__carrier").get(pk=trip.pk)
    existing = Invoice.objects.filter(trip=trip, kind=Invoice.Kind.FREIGHT).first()
    if existing:
        return existing
    order, carrier = trip.allocation.order, trip.allocation.carrier
    a = services.amounts(trip)
    route = f"{order.loading_point.name} — {order.unloading_point.name}"
    idle = idle_lines(trip)
    if order.rate_unit == Order.RateUnit.PER_T:
        quantity, unit = a["freight_weight_t"], "т"
    else:
        quantity, unit = Decimal(1), "рейс"
    redirect = _redirect_snapshot(trip)
    total = a["freight"] + idle["idle_total"] + idle["unloading_idle_total"] + redirect["redirect_total"]
    invoice = _create(
        trip, Invoice.Kind.FREIGHT, carrier, order.customer,
        description=f"Послуги з перевезення вантажу «{order.cargo_name}» за маршрутом {route}, ТТН № {trip.ttn_number}",
        quantity=quantity, unit=unit, price=trip.allocation.rate, **idle, **redirect, total=total,
        vat=vat_of(total, carrier.is_vat_payer), vat_payer=carrier.is_vat_payer,
    )
    from .corrections import after_issue

    after_issue(trip)
    return invoice
