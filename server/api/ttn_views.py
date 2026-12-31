"""ТТН (рішення 30.12.2026, хвиля 5): серія номерів ТТН вантажовідправника й реєстр ТТН.

Номер ТТН — «<префікс>-<рік>-<6 цифр>» у серії відправника (trips.models.next_ttn_number). Префікс і початковий
номер змінює лише адміністратор компанії (як реквізити); бачать усі працівники компанії.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from audit.services import log
from billing import freight_bills
from companies import roles as perm
from trips.models import Trip, TtnCounter

from . import access, filters
from .actions import validation_errors
from .pagination import paginated


def series_data(user, company) -> dict:
    year = timezone.localdate().year
    counter = TtnCounter.objects.filter(company=company, year=year).first()
    last = counter.last if counter else 0
    prefix = company.ttn_prefix or company.suggest_ttn_prefix()
    nxt = max(last + 1, company.ttn_start_number)
    return {
        "company": company.id,
        "is_shipper": company.is_shipper,
        "prefix": company.ttn_prefix,
        "suggested_prefix": prefix,
        "start_number": company.ttn_start_number,
        "year": year,
        "last_issued": last,
        "next_number": f"{prefix}-{year}-{nxt:06d}",
        "can_edit": access.can(user, perm.REQUISITES) and company.blocked_at is None,
    }


@api_view(["GET", "POST"])
@validation_errors
def ttn_series(request, pk):
    """GET — налаштування серії ТТН своєї компанії; POST {prefix, start_number} — зміна (адміністратор)."""
    company = get_object_or_404(access.companies(request.user), pk=pk)
    if request.method == "GET":
        return Response(series_data(request.user, company))
    access.require(request.user, perm.REQUISITES)
    access.require_not_blocked(company)
    data = request.data
    old = (company.ttn_prefix, company.ttn_start_number)
    if "prefix" in data:
        company.ttn_prefix = str(data.get("prefix") or "").strip().upper()
    if "start_number" in data:
        raw = str(data.get("start_number") or "").strip()
        if not raw.isdigit() or int(raw) < 1:
            raise ValidationError({"start_number": ["Початковий номер — ціле число від 1."]})
        company.ttn_start_number = int(raw)
    company.full_clean()
    with transaction.atomic():
        company.save(update_fields=["ttn_prefix", "ttn_start_number", "updated_at"])
        if (company.ttn_prefix, company.ttn_start_number) != old:
            log(request.user, "company_changed", company,
                f"Серія ТТН: префікс «{company.ttn_prefix or 'з назви'}», початковий номер {company.ttn_start_number}.",
                company=company)
    return Response(series_data(request.user, company))


# --- Реєстр ТТН (хвиля 5) ------------------------------------------------------------------------
# Лише ТТН, де компанія користувача — замовник, перевізник, відправник чи одержувач: той самий набір, що
# відкривається карткою рейсу (access.trips). Скасовані рейси ТТН не мають — у реєстр не потрапляють.
# Фільтри: date_from/date_to (дата рейсу), role (моя роль), q (№ ТТН, код платформи, авто, водій…) — як у
# списку рейсів (api/filters.py); party — контрагент (назва чи код ЄДРПОУ будь-якої сторони); sign — стан
# підписів е-ТТН (unsigned — ніхто, partial — відправник чи водій, signed — підписав одержувач); cargo — вид вантажу.

SIGN_STATES = {
    "unsigned": "Не підписано",
    "partial": "Підписано частково",
    "signed": "Підписав одержувач",
}
NO_SIGN = Q(signed_shipper_at__isnull=True, signed_driver_at__isnull=True, signed_consignee_at__isnull=True)


def sign_state(t) -> str:
    if t.signed_consignee_at:
        return "signed"
    if t.signed_shipper_at or t.signed_driver_at:
        return "partial"
    return "unsigned"


def registry_queryset(user, params):
    """ТТН для реєстру й Excel — рівно ті самі рядки. Неправильні значення фільтрів мовчки ігноруються."""
    qs = Trip.objects.filter(pk__in=access.trips(user).values("pk")).exclude(status=Trip.Status.CANCELLED)
    qs = filters.filter_trips(qs, params, user)
    if party := (params.get("party") or "").strip():
        q = Q()
        for field in ("allocation__order__customer", "allocation__carrier", "allocation__order__shipper",
                      "allocation__order__consignee", "consignee_override"):
            q |= Q(**{f"{field}__name__icontains": party}) | Q(**{f"{field}__code": party})
        qs = qs.filter(q)
    sign = params.get("sign")
    if sign == "unsigned":
        qs = qs.filter(NO_SIGN)
    elif sign == "partial":
        qs = qs.filter(signed_consignee_at__isnull=True).exclude(NO_SIGN)
    elif sign == "signed":
        qs = qs.filter(signed_consignee_at__isnull=False)
    if (params.get("cargo") or "").isdigit():
        qs = qs.filter(allocation__order__cargo_type_id=int(params["cargo"]))
    # рахунок і акт на фрахт: billed=yes — ТТН уже в рахунку, billed=no — доставлена, ще не в рахунку
    # (лише рейси, де компанія замовник чи перевізник; свій транспорт — без рахунків)
    billed = params.get("billed")
    if billed in ("yes", "no"):
        ids = access.company_ids(user)
        qs = qs.filter(Q(allocation__order__customer_id__in=ids) | Q(allocation__carrier_id__in=ids),
                       allocation__own_fleet=False)
        if billed == "yes":
            qs = qs.filter(freight_bill_lines__active=True)
        else:
            qs = qs.filter(status=Trip.Status.DELIVERED).exclude(freight_bill_lines__active=True)
    return qs.prefetch_related(freight_bills.active_lines_prefetch()).select_related(
        "allocation__carrier", "allocation__order__customer", "allocation__order__shipper",
        "allocation__order__consignee", "allocation__order__cargo_type", "consignee_override",
        "tractor", "trailer", "driver",
    ).defer("ttn_data").order_by("-date", "-id")


def _title(c) -> dict:
    return {"id": c.id, "title": str(c), "code": c.code}


def registry_row(t, ids, money: bool = False) -> dict:
    """money — користувач бачить суми: тоді замовнику й перевізнику — № рахунку й акта на фрахт, куди увійшла ТТН."""
    o = t.allocation.order
    consignee = t.cur_consignee
    roles = [r for r, cid in (("customer", o.customer_id), ("carrier", t.allocation.carrier_id),
                              ("shipper", o.shipper_id), ("consignee", consignee.id)) if cid in ids]
    return {
        "id": t.id,
        "ttn_number": t.ttn_number,
        "platform_code": t.platform_code,
        "date": t.date,
        "status": t.status,
        "status_display": t.get_status_display(),
        "order": {"id": o.id, "number": o.number},
        "order_ref": t.order_ref,
        "customer": _title(o.customer),
        "carrier": _title(t.allocation.carrier),
        "shipper": _title(o.shipper),
        "consignee": _title(consignee),
        "tractor": t.tractor.plate,
        "trailer": t.trailer.plate if t.trailer_id else "",
        "driver": t.driver.full_name if t.driver_id else "",  # ПІБ бачать усі сторони; посвідчення — ні
        "cargo": o.cargo_name,
        "cargo_type": o.cargo_type.name,
        "loaded_t": t.loaded_t,
        "unloaded_t": t.unloaded_t,
        "shortage_t": t.shortage_t,
        "signatures": {"shipper": t.signed_shipper_at, "driver": t.signed_driver_at,
                       "consignee": t.signed_consignee_at},
        "sign_state": sign_state(t),
        "sign_state_display": SIGN_STATES[sign_state(t)],
        "my_roles": roles,
        **(_bill(t, roles) if money else {}),
    }


def _bill(t, roles) -> dict:
    """Рахунок і акт на фрахт ТТН: лише сторонам документа (замовник і перевізник); свій транспорт — без рахунку."""
    if t.allocation.own_fleet or not ({"customer", "carrier"} & set(roles)):
        return {}
    line = freight_bills.active_line(t)
    return {"freight_bill": freight_bills.link(line),
            "billable": line is None and t.status == Trip.Status.DELIVERED}


@api_view(["GET"])
def ttn_registry(request):
    """GET /api/ttn/ — реєстр ТТН сторінками (?limit=&offset=), фільтри — див. вище."""
    ids = access.company_ids(request.user)
    qs = registry_queryset(request.user, request.query_params)
    money = access.sees_money(request.user)
    return paginated(request, qs, lambda rows: [registry_row(t, ids, money) for t in rows],
                     sign_states=[{"value": k, "label": v} for k, v in SIGN_STATES.items()])


ROLE_LABEL = {"customer": "замовник", "carrier": "перевізник", "shipper": "відправник", "consignee": "одержувач"}


def ttn_report(request):
    """Excel «Реєстр ТТН» — ті самі рядки й фільтри, що на екрані (api/report_views.py, REPORTS["ttn"])."""
    from .export import DATE, DATETIME, TONNES, Col, Export, Sheet

    user = request.user
    ids = access.company_ids(user)
    qs = registry_queryset(user, request.query_params)
    cols = [
        Col("№ ТТН", width=18), Col("Дата", DATE), Col("Код платформи", width=15), Col("Замовлення", width=10),
        Col("Вантажовідправник", width=26), Col("Вантажоодержувач", width=26), Col("Перевізник", width=26),
        Col("Замовник", width=26), Col("Тягач", width=11), Col("Причіп", width=11), Col("Водій", width=24),
        Col("Вантаж", width=24), Col("Завантажено, т", TONNES), Col("Вивантажено, т", TONNES),
        Col("Недостача, т", TONNES), Col("Статус рейсу", width=14), Col("Підписи е-ТТН", width=18),
        Col("Підписав відправник", DATETIME), Col("Підписав водій", DATETIME), Col("Підписав одержувач", DATETIME),
        Col("Моя роль", width=18),
    ]
    money = access.sees_money(user)
    if money:
        cols.append(Col("Рахунок на фрахт / акт", width=20))

    def rows():
        for t in qs.iterator(chunk_size=500):
            r = registry_row(t, ids, money)
            yield [
                t.ttn_number, t.date, t.platform_code, t.order_ref, r["shipper"]["title"], r["consignee"]["title"],
                r["carrier"]["title"], r["customer"]["title"], r["tractor"], r["trailer"], r["driver"], r["cargo"],
                t.loaded_t, t.unloaded_t, t.shortage_t, t.get_status_display(), r["sign_state_display"],
                t.signed_shipper_at, t.signed_driver_at, t.signed_consignee_at,
                ", ".join(ROLE_LABEL[x] for x in r["my_roles"]),
            ] + ([_bill_text(r)] if money else [])

    return Export("reiestr-ttn", [Sheet("Реєстр ТТН", cols, rows())])


def _bill_text(r: dict) -> str:
    bill = r.get("freight_bill")
    if bill:
        return f"№ {bill['invoice_number']} / {bill['act_number']}"
    return "ще не в рахунку" if r.get("billable") else ""
