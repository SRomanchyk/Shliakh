"""Рахунок і акт на фрахт з вибраних ТТН (правила — billing/freight_bills.py).

Хто що може:
- бачать документ перевізник і замовник — посади з правом «суми» (керівник, логіст, бухгалтер); диспетчер — ні;
  чужий документ — «не знайдено»;
- формує й анулює перевізник (право «суми»; диспетчер ні); замовник формувати не може — лише за своїми ТТН
  як перевізник;
- підписує акт або пише зауваження замовник — керівник чи бухгалтер (право «резерв», як інші фінансові документи).
Реєстр у Excel — freight_bills_report (адреса /api/reports/freight_bills/).
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from billing import freight_bills as fb
from billing.models import FreightBill
from companies import roles as perm

from . import access
from .export import DATE, TONNES, UAH, Col, Export, Sheet


def _bills(user):
    access.require(user, perm.MONEY)  # рахунки — це суми
    return fb.bills_for(access.company_ids(user))


def _date(params, key):
    try:
        return parse_date(str(params.get(key) or ""))
    except ValueError:
        return None


def _filtered(request):
    """Фільтри списку: side=carrier|customer, state, partner (id контрагента), date_from / date_to (дата документа),
    q — № рахунку, № акта чи № ТТН."""
    ids = access.company_ids(request.user)
    params = request.query_params
    qs = _bills(request.user)
    side = params.get("side")
    if side == "carrier":
        qs = qs.filter(carrier_id__in=ids)
    elif side == "customer":
        qs = qs.filter(customer_id__in=ids)
    states = [s for s in (params.get("state") or "").split(",") if s in FreightBill.State.values]
    if states:
        qs = qs.filter(state__in=states)
    if (params.get("partner") or "").isdigit():
        pid = int(params["partner"])
        qs = qs.filter(carrier_id=pid) | qs.filter(customer_id=pid)
    if d := _date(params, "date_from"):
        qs = qs.filter(date__gte=d)
    if d := _date(params, "date_to"):
        qs = qs.filter(date__lte=d)
    q = " ".join((params.get("q") or "").split())[:60]
    if q:
        qs = (qs.filter(invoice_number__icontains=q) | qs.filter(act_number__icontains=q)
              | qs.filter(lines__ttn_number__icontains=q)).distinct()
    return qs


@api_view(["GET"])
def freight_bills(request):
    """Рахунки й акти на фрахт моїх компаній (виставлені й отримані), найновіші спершу."""
    ids = access.company_ids(request.user)
    qs = _filtered(request).annotate(lines_count=Count("lines")).order_by("-date", "-id")[:300]
    company = access.membership(request.user).company if access.membership(request.user) else None
    return Response({
        "can_create": bool(company and company.is_carrier),
        "can_sign": access.can(request.user, perm.RESERVE),
        "results": [{**fb.brief(b), "side": "carrier" if b.carrier_id in ids else "customer"} for b in qs],
    })


@api_view(["GET", "POST"])
def freight_bill_create(request):
    """GET — ТТН, які можна включити (фільтри: customer, order, date_from, date_to, q); заблоковані — з причиною.
    POST {trip_ids: [...]} — сформувати рахунок і акт."""
    access.require(request.user, perm.MONEY)
    m = access.membership(request.user)
    if m is None:
        raise Http404
    if request.method == "GET":
        rows = [fb.candidate_row(t) for t in fb.candidates({m.company_id}, request.query_params)[:500]]
        customers = sorted({(r["customer"]["id"], r["customer"]["name"]) for r in rows}, key=lambda x: x[1])
        return Response({"results": rows, "customers": [{"id": i, "name": n} for i, n in customers]})
    access.require_writable(request.user)
    if not m.company.is_carrier:
        raise PermissionDenied("Рахунок і акт на фрахт формує перевізник.")
    trip_ids = request.data.get("trip_ids")
    if not isinstance(trip_ids, list):
        raise ValidationError({"detail": "Передайте список ТТН (trip_ids)."})
    try:
        bill = fb.create(m.company, trip_ids, request.user)
    except DjangoValidationError as e:
        raise ValidationError({"detail": e.messages[0]}) from e
    return Response(_doc(request, bill), status=201)


def _doc(request, bill: FreightBill) -> dict:
    ids = access.company_ids(request.user)
    as_customer = bill.customer_id in ids
    as_carrier = bill.carrier_id in ids
    open_ = bill.state in fb.OPEN_STATES
    return {**fb.document(bill), "side": "carrier" if as_carrier else "customer",
            "can_sign": as_customer and open_ and access.can(request.user, perm.RESERVE),
            "can_cancel": as_carrier and open_}


@api_view(["GET"])
def freight_bill(request, pk):
    bill = get_object_or_404(_bills(request.user), pk=pk)
    return Response(_doc(request, bill))


def _for_action(request, pk, side: str) -> FreightBill:
    access.require_writable(request.user)
    bill = get_object_or_404(_bills(request.user), pk=pk)
    ids = access.company_ids(request.user)
    if side == "customer":
        if bill.customer_id not in ids:
            raise PermissionDenied("Акт підписує або заперечує замовник.")
        if not access.can(request.user, perm.RESERVE):
            raise PermissionDenied("Акт підписує або заперечує керівник чи бухгалтер.")
    elif bill.carrier_id not in ids:
        raise PermissionDenied("Анулювати рахунок і акт може лише перевізник, що його сформував.")
    return bill


def _act(request, pk, side, fn, *args):
    bill = _for_action(request, pk, side)
    try:
        bill = fn(bill, request.user, *args)
    except DjangoValidationError as e:
        raise ValidationError({"detail": e.messages[0]}) from e
    return Response(_doc(request, bill))


@api_view(["POST"])
def freight_bill_sign(request, pk):
    """Замовник підписує акт (імітація КЕП; справжній підпис — через Вчасно ЕДО)."""
    return _act(request, pk, "customer", fb.sign)


@api_view(["POST"])
def freight_bill_object(request, pk):
    return _act(request, pk, "customer", fb.object_to, request.data.get("text", ""))


@api_view(["POST"])
def freight_bill_cancel(request, pk):
    return _act(request, pk, "carrier", fb.cancel, request.data.get("reason", ""))


# --- Excel ----------------------------------------------------------------------------------------------

def freight_bills_report(request) -> Export:
    """Аркуш «Рахунки й акти» й аркуш «ТТН у документах» — ті самі фільтри, що в списку."""
    ids = access.company_ids(request.user)
    qs = list(_filtered(request).annotate(lines_count=Count("lines")).order_by("-date", "-id"))
    bills = Sheet("Рахунки й акти", [
        Col("№ рахунку", width=12), Col("№ акта", width=12), Col("Дата", DATE), Col("Перевізник", width=28),
        Col("ЄДРПОУ перевізника", width=12), Col("Замовник", width=28), Col("ЄДРПОУ замовника", width=12),
        Col("Моя роль", width=12), Col("ТТН", width=8), Col("Тонн", TONNES), Col("Фрахт, грн", UAH),
        Col("Простій, грн", UAH), Col("Доплати за маршрут, грн", UAH), Col("Коригування простою, грн", UAH),
        Col("Разом, грн", UAH), Col("у т. ч. ПДВ, грн", UAH), Col("Стан", width=28),
    ], ([b.invoice_number, b.act_number, b.date, (b.issuer_details or {}).get("name") or str(b.carrier),
         (b.issuer_details or {}).get("code", ""), (b.payer_details or {}).get("name") or str(b.customer),
         (b.payer_details or {}).get("code", ""), "перевізник" if b.carrier_id in ids else "замовник",
         b.lines_count, b.tonnes, b.freight_total, b.idle_total, b.redirect_total, b.adjust_total, b.total, b.vat,
         b.get_state_display()] for b in qs), key="bills")

    def lines():
        for b in qs:
            for ln in b.lines.all().order_by("position"):
                yield [b.invoice_number, b.act_number, ln.position, ln.ttn_number, ln.trip_date, ln.delivered_on,
                       ln.order_number, ln.route, ln.cargo, ln.weight_t, ln.price, ln.unit, ln.freight, ln.idle_sum,
                       ln.redirect_total, ln.adjust_total, ln.total, "так" if ln.active else "ні (анульовано)"]

    lines_sheet = Sheet("ТТН у документах", [
        Col("№ рахунку", width=12), Col("№ акта", width=12), Col("№ рядка"), Col("ТТН", width=18),
        Col("Дата ТТН", DATE), Col("Доставлено", DATE), Col("Замовлення", width=10), Col("Маршрут", width=40),
        Col("Вантаж", width=20), Col("Вага, т", TONNES), Col("Ставка, грн", UAH), Col("Од. ставки", width=8),
        Col("Фрахт, грн", UAH), Col("Простій, грн", UAH), Col("Доплати за маршрут, грн", UAH),
        Col("Коригування простою, грн", UAH), Col("Сума, грн", UAH), Col("Чинний", width=10),
    ], lines(), key="lines")
    return Export("rakhunky-akty-frakht", [bills, lines_sheet])
