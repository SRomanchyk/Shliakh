"""Компенсації недовозів і пошкоджень (задача 2.7): претензія, акт врегулювання, коригування простою.

Тут — лише перевірка, ХТО діє; правила — у trips/compensation.py.
- бачать — сторони договору рейсу (замовник і перевізник), посади, що бачать суми (керівник, логіст,
  бухгалтер; диспетчер — ні, рішення 28.12.2026). Відправник і одержувач компенсацій не бачать;
- претензію формує замовник (посада з правом «рейси» й доступом до сум);
- акт підписують замовник і перевізник — посади з правом підпису (як договір-заявку);
- спосіб компенсації обирає замовник, доки акт не підписано.
Реєстр компенсацій у Excel — compensations_report (адреса /api/reports/compensations/).
"""

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from companies import roles as perm
from trips import compensation as comp_services
from trips.models import Compensation, Dispute

from . import access
from .actions import trip_roles, validation_errors
from .export import DATE, DATETIME, UAH, Col, Export, Sheet

CONTRACT = {access.CUSTOMER, access.CARRIER}


def _sides(user, trip) -> set:
    """Ролі користувача як сторони договору цього рейсу, якщо він бачить суми; інакше — порожньо."""
    if not access.sees_money(user) or trip.own_fleet:  # власний транспорт: компенсацій немає
        return set()
    return trip_roles(user, trip) & CONTRACT


def _actions(user, comp: Compensation, sides: set) -> dict:
    writable = access.blocked_company(user) is None
    signer = writable and access.can(user, perm.SIGN) and comp.state == Compensation.State.SETTLEMENT
    return {
        "sign_customer": signer and access.CUSTOMER in sides and comp.customer_signed_at is None,
        "sign_carrier": signer and access.CARRIER in sides and comp.carrier_signed_at is None,
        "method": signer and access.CUSTOMER in sides and comp.kind != Compensation.Kind.IDLE
        and comp.customer_signed_at is None and comp.carrier_signed_at is None,
    }


def brief(user, comp: Compensation, sides: set) -> dict:
    docs = (["claim"] if comp.claim_at else []) + (["act"] if comp.is_settled else [])
    return {
        "id": comp.id, "number": comp.number, "kind": comp.kind, "kind_display": comp.get_kind_display(),
        "state": comp.state, "state_display": comp.get_state_display(), "dispute_id": comp.dispute_id,
        "payer": comp.payer, "payer_display": comp.get_payer_display(),
        "claimed_amount": comp.claimed_amount, "amount": comp.amount, "limit_amount": comp.limit_amount,
        "method": comp.method, "method_display": comp.get_method_display(),
        "withheld_amount": comp.withheld_amount, "separate_amount": comp.separate_amount,
        "freight_amount": comp.freight_amount, "invoiced_idle": comp.invoiced_idle,
        "settlement_due_at": comp.settlement_due_at, "customer_signed_at": comp.customer_signed_at,
        "carrier_signed_at": comp.carrier_signed_at, "accepted_by_silence": comp.accepted_by_silence,
        "docs": docs, "actions": _actions(user, comp, sides),
    }


@api_view(["GET"])
def trip_compensations(request, pk):
    """Компенсації рейсу й спори, з яких замовник може сформувати претензію."""
    trip = get_object_or_404(access.trips(request.user).select_related("allocation__order"), pk=pk)
    return _detail(request, trip)


def _detail(request, trip):
    sides = _sides(request.user, trip)
    if not sides:
        return Response({"items": [], "can_claim": [], "insured": False})
    items = trip.compensations.select_related("dispute").order_by("created_at")
    can_claim = []
    if access.CUSTOMER in sides and access.can(request.user, perm.TRIPS) and access.blocked_company(request.user) is None:
        can_claim = [{"id": d.id, "reason_display": d.get_reason_display(), "claim_amount": d.claim_amount}
                     for d in trip.disputes.filter(state__in=Dispute.ACTIVE) if comp_services.can_claim(d)]
    return Response({"items": [brief(request.user, c, sides) for c in items], "can_claim": can_claim,
                     "insured": trip.order.insured})


@api_view(["POST"])
@validation_errors
def form_claim(request, pk):
    """Замовник формує претензію перевізнику за спором про недостачу чи пошкодження."""
    dispute = get_object_or_404(
        Dispute.objects.filter(trip__in=access.trips(request.user)).select_related("trip__allocation__order"), pk=pk,
    )
    access.require_writable(request.user)
    access.require(request.user, perm.TRIPS)
    if access.CUSTOMER not in _sides(request.user, dispute.trip):
        raise PermissionDenied("Претензію формує замовник рейсу (керівник або логіст).")
    comp_services.form_claim(dispute, request.user)
    return _detail(request, dispute.trip)


def _compensation(request, pk) -> tuple[Compensation, set]:
    comp = get_object_or_404(
        Compensation.objects.filter(trip__in=access.trips(request.user))
        .select_related("trip__allocation__order", "dispute"), pk=pk,
    )
    sides = _sides(request.user, comp.trip)
    if not sides:
        raise PermissionDenied("Документи компенсації бачать замовник і перевізник (посади, що бачать суми).")
    return comp, sides


@api_view(["GET"])
def compensation_document(request, pk):
    comp, sides = _compensation(request, pk)
    return Response({**comp_services.document(comp), "actions": _actions(request.user, comp, sides)})


@api_view(["POST"])
@validation_errors
def sign_settlement(request, pk):
    """Підпис акта врегулювання: {"role": "customer"|"carrier"} — якщо компанія в обох ролях."""
    comp, sides = _compensation(request, pk)
    access.require_writable(request.user)
    access.require(request.user, perm.SIGN)
    wanted = request.data.get("role")
    pending = [s for s in (access.CUSTOMER, access.CARRIER)
               if s in sides and getattr(comp, comp_services.SIDES[s]) is None]
    side = wanted if wanted in pending else (pending[0] if pending else None)
    if side is None:
        raise PermissionDenied("Ваша сторона вже підписала цей акт.")
    comp_services.sign_settlement(comp, side, request.user)
    return _detail(request, comp.trip)


@api_view(["POST"])
@validation_errors
def set_method(request, pk):
    """Замовник обирає спосіб компенсації: withhold | insurance | separate."""
    comp, sides = _compensation(request, pk)
    access.require_writable(request.user)
    access.require(request.user, perm.SIGN)
    if access.CUSTOMER not in sides:
        raise PermissionDenied("Спосіб компенсації обирає замовник.")
    comp_services.set_method(comp, str(request.data.get("method") or ""), request.user)
    return _detail(request, comp.trip)


# --- Реєстр компенсацій у Excel ---------------------------------------------------------------

def compensations_report(request) -> Export:
    """Компенсації, де компанія — замовник або перевізник рейсу. Параметри: date_from, date_to (дата
    рейсу, як у «Фінансах»), q — № документа чи ТТН, state — стани через кому."""
    from .report_views import _date  # той самий розбір дат, що в інших реєстрах

    user = request.user
    access.require(user, perm.MONEY)
    ids = access.company_ids(user)
    params = request.query_params
    qs = Compensation.objects.filter(Q(trip__allocation__order__customer_id__in=ids)
                                     | Q(trip__allocation__carrier_id__in=ids))
    date_from, date_to = _date(params, "date_from"), _date(params, "date_to")
    if date_from:
        qs = qs.filter(trip__date__gte=date_from)
    if date_to:
        qs = qs.filter(trip__date__lte=date_to)
    states = [s for s in (params.get("state") or "").split(",") if s in Compensation.State.values]
    if states:
        qs = qs.filter(state__in=states)
    q = " ".join((params.get("q") or "").split())[:100]
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(trip__ttn_number__icontains=q))
    qs = qs.select_related("trip__allocation__order__customer", "trip__allocation__carrier", "dispute") \
        .order_by("-trip__date", "number")
    cols = [
        Col("№ документа", width=16), Col("ТТН", width=14), Col("Дата рейсу", DATE), Col("Замовлення", width=10),
        Col("Роль", width=11), Col("Контрагент", width=28), Col("Вид", width=22), Col("Стан", width=28),
        Col("Причина спору", width=22), Col("Сума претензії, грн", UAH), Col("Сума за актом, грн", UAH),
        Col("Межа (вартість вантажу), грн", UAH), Col("Хто платить", width=11), Col("Спосіб", width=26),
        Col("Фрахт рейсу, грн", UAH), Col("Утримується з фрахту, грн", UAH), Col("Окремою вимогою, грн", UAH),
        Col("Простій у рахунку, грн", UAH), Col("Претензія", DATETIME), Col("Акт сформовано", DATETIME),
        Col("Підписав замовник", DATETIME), Col("Підписав перевізник", DATETIME), Col("Прийнято мовчанням", width=10),
    ]

    def rows():
        for c in qs.iterator(chunk_size=500):
            t, o = c.trip, c.trip.allocation.order
            as_customer = o.customer_id in ids
            yield [
                c.number, t.ttn_number, t.date, o.number, "замовник" if as_customer else "перевізник",
                t.allocation.carrier if as_customer else o.customer, c.get_kind_display(), c.get_state_display(),
                c.dispute.get_reason_display(), c.claimed_amount, c.amount, c.limit_amount, c.get_payer_display(),
                c.get_method_display() if c.kind != Compensation.Kind.IDLE else "коригування до рахунку на фрахт",
                c.freight_amount, c.withheld_amount, c.separate_amount, c.invoiced_idle, c.claim_at,
                c.settlement_at, c.customer_signed_at, c.carrier_signed_at, c.accepted_by_silence,
            ]

    return Export("kompensatsii", [Sheet("Компенсації", cols, rows())])
