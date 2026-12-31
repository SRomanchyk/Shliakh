"""Місячні акти послуг платформи (billing/statements.py) і акти звірки (billing/reconciliation.py).

Суми бачать керівник, логіст і бухгалтер (право «суми»); диспетчер — ні. Акт підписує або заперечує
керівник чи бухгалтер (право «резерв» — ті самі люди, що відповідають за оплату). Чужі акти й звірки
з компаніями, з якими немає спільних угод, — «не знайдено».
"""

import datetime

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from audit.services import log
from billing import reconciliation, statements
from billing.models import PlatformAct
from companies import roles as perm
from companies.models import Company

from . import access
from .export import DATE, TONNES, UAH, Col, Export, Sheet


def _acts(user):
    access.require(user, perm.MONEY)
    ids = access.company_ids(user)
    statements.accept_overdue(customer_ids=ids)  # мовчання: строк минув — акт прийнято
    return statements.acts_for(ids)


@api_view(["GET"])
def platform_acts(request):
    """Акти послуг платформи моєї компанії (замовника), найновіші спершу. ?year= — за рік."""
    qs = _acts(request.user).annotate(lines_count=Count("lines"))
    year = request.query_params.get("year")
    if year and year.isdigit():
        qs = qs.filter(year=int(year))
    return Response({
        "accept_days": statements.accept_days(),
        "can_sign": access.can(request.user, perm.RESERVE),
        "results": [statements.brief(a) for a in qs.order_by("-period", "-id")[:120]],
    })


@api_view(["GET"])
def platform_act(request, pk):
    act = get_object_or_404(_acts(request.user), pk=pk)
    return Response({**statements.document(act), "can_sign": access.can(request.user, perm.RESERVE)})


def _act_for_action(request, pk) -> PlatformAct:
    access.require_writable(request.user)
    act = get_object_or_404(_acts(request.user), pk=pk)
    if not access.can(request.user, perm.RESERVE):
        raise PermissionDenied("Акт підписує або заперечує керівник чи бухгалтер.")
    return act


@api_view(["POST"])
def platform_act_sign(request, pk):
    """Замовник підписує акт (імітація КЕП; справжній підпис — через Вчасно ЕДО)."""
    act = _act_for_action(request, pk)
    try:
        act = statements.sign(act, request.user)
    except DjangoValidationError as e:
        raise ValidationError({"detail": e.messages[0]}) from e
    log(request.user, "platform_act_signed", act, f"Підписано акт послуг платформи № {act.number} "
        f"за {statements.period_title(act.period)}: {act.total} грн", company=act.customer)
    return Response({**statements.document(act), "can_sign": True})


@api_view(["POST"])
def platform_act_object(request, pk):
    """Зауваження до акта: акт не приймається мовчанням, оператор отримує сповіщення."""
    act = _act_for_action(request, pk)
    try:
        act = statements.object_to(act, request.user, request.data.get("text", ""))
    except DjangoValidationError as e:
        raise ValidationError({"detail": e.messages[0]}) from e
    log(request.user, "platform_act_objected", act, f"Зауваження до акта № {act.number}: {act.objection}",
        company=act.customer)
    return Response({**statements.document(act), "can_sign": True})


# --- Акт звірки -------------------------------------------------------------------------------------------

def _period(params) -> tuple[datetime.date, datetime.date]:
    today = timezone.localdate()
    try:
        date_from = parse_date(params.get("date_from") or "") or today.replace(month=1, day=1)
        date_to = parse_date(params.get("date_to") or "") or today
    except ValueError:
        raise ValidationError({"detail": "Дати мають бути у форматі РРРР-ММ-ДД."}) from None
    if date_from > date_to:
        raise ValidationError({"detail": "Початок періоду пізніше за кінець."})
    return date_from, date_to


def _reconciliation(request) -> dict:
    """?counterparty=<id компанії> або platform; date_from, date_to (типово — з початку року по сьогодні)."""
    from .counterparty_views import _links  # ті самі правила «хто мій контрагент», що й у списку

    user = request.user
    access.require(user, perm.MONEY)
    m = access.membership(user)
    if m is None:
        raise Http404
    params = request.query_params
    date_from, date_to = _period(params)
    target = (params.get("counterparty") or "").strip()
    if target == "platform":
        other = None
    elif target.isdigit():
        links, _, _ = _links(user)
        if int(target) not in links:
            raise Http404
        other = Company.objects.get(pk=int(target))
    else:
        raise ValidationError({"detail": "Вкажіть контрагента (counterparty=<id>) або counterparty=platform."})
    return reconciliation.statement(m.company, other, date_from, date_to)


@api_view(["GET"])
def reconciliation_view(request):
    return Response(_reconciliation(request))


# --- Excel ----------------------------------------------------------------------------------------------

def platform_acts_report(request) -> Export:
    """Акти послуг платформи: аркуш «Акти» й аркуш «Рейси в актах»."""
    qs = list(_acts(request.user).annotate(lines_count=Count("lines")).order_by("-period", "-id"))
    acts_sheet = Sheet("Акти", [
        Col("№ акта", width=12), Col("Дата", DATE), Col("Місяць", width=16), Col("Рейсів"), Col("Тонн", TONNES),
        Col("Разом, грн", UAH), Col("у т. ч. ПДВ, грн", UAH), Col("Сплачено резервами, грн", UAH),
        Col("До сплати, грн", UAH), Col("№ рахунку за місяць", width=14), Col("Стан", width=28),
    ], ([a.number, a.date, statements.period_title(a.period), a.lines_count, a.tonnes, a.total, a.vat,
         a.reserved_total, a.due_total, a.invoice_number, a.get_state_display()] for a in qs), key="acts")

    def lines():
        for a in qs:
            for ln in a.lines.all().order_by("delivered_on", "id"):
                yield [a.number, ln.ttn_number, ln.trip_date, ln.delivered_on, ln.route, ln.tonnes, ln.fee_per_t,
                       ln.tariff, ln.total, "так" if ln.paid_by_reserve else "ні"]

    lines_sheet = Sheet("Рейси в актах", [
        Col("№ акта", width=12), Col("ТТН", width=18), Col("Дата рейсу", DATE), Col("Доставлено", DATE),
        Col("Маршрут", width=40), Col("Тонн", TONNES), Col("Ставка, грн/т", UAH), Col("Тариф", width=24),
        Col("Сума, грн", UAH), Col("Сплачено через резерв", width=10),
    ], lines(), key="lines")
    return Export("akty-platformy", [acts_sheet, lines_sheet])


def reconciliation_report(request) -> Export:
    data = _reconciliation(request)
    me, other = data["company"]["name"], data["counterparty"]["name"]
    rows = [[None, "Сальдо на початок", data["opening"] if data["opening"] > 0 else None,
             -data["opening"] if data["opening"] < 0 else None]]
    rows += [[r["date"], r["document"], r["debit"] or None, r["credit"] or None] for r in data["rows"]]
    rows += [[None, "Обороти за період", data["debit"], data["credit"]],
             [None, "Сальдо на кінець", data["closing"] if data["closing"] > 0 else None,
              -data["closing"] if data["closing"] < 0 else None],
             [None, data["closing_text"], None, None]]
    sheet = Sheet("Акт звірки", [Col("Дата", DATE), Col(f"Документ ({me} — {other})", width=60),
                                 Col(f"Дебет {me}, грн", UAH), Col(f"Кредит {me}, грн", UAH)], rows)
    return Export("akt-zvirky", [sheet])
