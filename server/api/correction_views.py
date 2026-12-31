"""Коригування до рахунків (хвиля 6: гроші й документи; правила — billing/corrections.py).

Бачать ті самі, хто бачить рахунок: виставник і платник (фрахт — перевізник і замовник, послуги платформи —
замовник), лише посади з доступом до сум (диспетчер — ні, рішення 28.12.2026). Чуже — «не знайдено».
Реєстр у Excel — corrections_report (адреса /api/reports/corrections/).
"""

from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from billing import corrections
from billing.models import Invoice, InvoiceCorrection
from companies import roles as perm
from trips.models import Trip

from . import access
from .export import DATE, UAH, Col, Export, Sheet


def _trip(user, pk) -> Trip:
    trip = get_object_or_404(
        access.trips(user).select_related("allocation__order__customer", "allocation__carrier"), pk=pk,
    )
    access.require(user, perm.MONEY)  # коригування — це суми
    return trip


@api_view(["GET"])
def trip_corrections(request, pk):
    """Коригування рахунків рейсу, які бачить користувач, і підсумок для розрахунків."""
    trip = _trip(request.user, pk)
    ids = access.company_ids(request.user)
    items = corrections.visible(trip, ids)
    as_customer = trip.allocation.order.customer_id in ids
    return Response({"items": [corrections.brief(c) for c in items],
                     "finance": corrections.finance_info(trip, as_customer) if items else None})


@api_view(["GET"])
def correction_document(request, pk, cid):
    """Друкована форма коригування."""
    trip = _trip(request.user, pk)
    found = next((c for c in corrections.visible(trip, access.company_ids(request.user)) if c.pk == cid), None)
    if found is None:
        raise Http404
    return Response(corrections.document(found))


# --- Реєстр коригувань у Excel -------------------------------------------------------------------

def corrections_report(request) -> Export:
    """Коригування, де компанія — виставник або платник (як рахунки). Параметри: date_from, date_to (дата
    коригування), kind — freight / commission, q — № коригування, № рахунку чи ТТН."""
    from .report_views import _date  # той самий розбір дат, що в інших реєстрах

    user = request.user
    access.require(user, perm.MONEY)
    ids = access.company_ids(user)
    params = request.query_params
    qs = InvoiceCorrection.objects.filter(Q(issuer_id__in=ids) | Q(payer_id__in=ids))
    kinds = [k for k in (params.get("kind") or "").split(",") if k]
    if set(kinds) - set(Invoice.Kind.values):
        raise ValidationError({"detail": "Невідомий вид рахунку."})
    if kinds:
        qs = qs.filter(invoice__kind__in=kinds)
    date_from, date_to = _date(params, "date_from"), _date(params, "date_to")
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    q = " ".join((params.get("q") or "").split())[:100]
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(invoice__number__icontains=q) | Q(trip__ttn_number__icontains=q))
    qs = qs.select_related("invoice", "issuer", "payer", "trip__allocation__order").order_by("-date", "-id")
    cols = [
        Col("№ коригування", width=12), Col("Дата", DATE), Col("До рахунку №", width=12), Col("Дата рахунку", DATE),
        Col("Вид рахунку", width=28), Col("Виставник", width=28), Col("ЄДРПОУ виставника", width=12),
        Col("Платник", width=28), Col("ЄДРПОУ платника", width=12), Col("ТТН", width=16), Col("Замовлення", width=10),
        Col("Причина", width=30), Col("Підстава", width=40), Col("Було, грн", UAH), Col("Стало, грн", UAH),
        Col("Різниця, грн", UAH), Col("у т. ч. ПДВ, грн", UAH), Col("Платник ПДВ", width=9),
    ]

    def rows():
        for c in qs.iterator(chunk_size=500):
            issuer, payer = c.issuer_details or {}, c.payer_details or {}
            yield [
                c.number, c.date, c.invoice.number, c.invoice.date, c.invoice.get_kind_display(),
                issuer.get("name") or (c.issuer if c.issuer_id else "Платформа «Шлях»"), issuer.get("code", ""),
                payer.get("name") or c.payer, payer.get("code", ""), c.trip.ttn_number, c.trip.allocation.order.number,
                c.get_reason_display(), c.basis, c.before_total, c.after_total, c.difference, c.vat, c.vat_payer,
            ]

    return Export("koryguvannia", [Sheet("Коригування рахунків", cols, rows())])
