"""Дашборд оператора платформи в адмінці: /admin/analytics/ (лише staff, через admin_site.admin_view).

Період — за датою рейсу (?date_from=&date_to=, без дат — поточний місяць). Показує:
- обсяг перевезень: рейси, тонни, сума фрахту (без власного транспорту замовників);
- дохід платформи за 10 грн/т (PLATFORM_FEE_PER_T): зарезервовані рейси — за ставкою з резерву (старі — за
  відсотком), решта — за тарифом замовника на дату рейсу (billing.tariffs); окремо пільгові місяці — тонни
  й недоотримана сума за загальною ставкою;
- нові й активні компанії, акредитація в черзі, відкриті спори й скарги, популярні маршрути.
?format=xlsx — те саме у файлі Excel.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone

from billing.models import CompanyTariff
from billing.tariffs import default_fee_per_t
from companies.models import Company, CompanyDocument
from fleet.models import FleetComplaint
from trips.models import Dispute, SiteReport, Trip

from . import export
from .analytics import DELIVERED, FREIGHT, O, PAID, S, WEIGHT, ZERO, _d, period
from .export import DATE, INT, TONNES, UAH, Col, Export, Sheet

CENT = Decimal("0.01")
TOP = 10


def _tariff_resolver(customer_ids):
    """Тариф замовника на дату — як billing.tariffs.tariff_on, але всі тарифи одним запитом."""
    by_company = defaultdict(list)
    for t in CompanyTariff.objects.filter(company_id__in=customer_ids).order_by("-valid_from", "-id"):
        by_company[t.company_id].append(t)

    def on(company_id, day):
        for t in by_company.get(company_id, ()):
            if t.valid_from <= day and (t.valid_to is None or t.valid_to >= day):
                return t
        return None

    return on


def revenue(qs) -> dict:
    """Дохід платформи з рейсів набору qs (власний транспорт не рахується)."""
    default = default_fee_per_t()
    rows = list(qs.filter(PAID).annotate(fr=FREIGHT, w=WEIGHT).values(
        "date", f"{O}customer_id", "unloaded_t", "fr", "w", "payment__id", "payment__fee_per_t",
        "payment__commission_percent",
    ))
    tariff_on = _tariff_resolver({r[f"{O}customer_id"] for r in rows})
    out = {"fee": ZERO, "fee_final": ZERO, "fee_planned": ZERO, "tonnes": ZERO, "trips": len(rows),
           "welcome_trips": 0, "welcome_t": ZERO, "welcome_foregone": ZERO, "welcome_companies": set(),
           "individual_trips": 0, "legacy_trips": 0, "default_fee_per_t": default}
    for r in rows:
        w = r["w"] or ZERO
        tariff = tariff_on(r[f"{O}customer_id"], r["date"])
        if r["payment__id"] and r["payment__fee_per_t"] is None and r["payment__commission_percent"] is not None:
            fee = (r["fr"] * r["payment__commission_percent"] / 100).quantize(CENT)  # резерв до 29.12.2026
            out["legacy_trips"] += 1
        else:
            rate = r["payment__fee_per_t"] if r["payment__id"] else (tariff.fee_per_t if tariff else default)
            fee = (rate * w).quantize(CENT)
        if tariff and tariff.welcome:
            out["welcome_trips"] += 1
            out["welcome_t"] += w
            out["welcome_foregone"] += (default * w).quantize(CENT)
            out["welcome_companies"].add(r[f"{O}customer_id"])
        elif tariff:
            out["individual_trips"] += 1
        out["fee"] += fee
        out["fee_final" if r["unloaded_t"] is not None else "fee_planned"] += fee
        out["tonnes"] += w
    out["welcome_companies"] = len(out["welcome_companies"])
    return out


def operator_data(d_from, d_to) -> dict:
    qs = Trip.objects.filter(date__gte=d_from, date__lte=d_to).exclude(status=S.CANCELLED)
    volume = qs.order_by().aggregate(
        trips=Count("id"), delivered=Count("id", filter=DELIVERED), tonnes=Sum("unloaded_t", filter=DELIVERED),
        weight=Sum(WEIGHT), freight=Sum(FREIGHT, filter=PAID), own=Count("id", filter=Q(allocation__own_fleet=True)),
        in_work=Count("id", filter=Q(status__in=Trip.ACTIVE)),
    )
    volume = {k: (_d(v) if k in ("tonnes", "weight", "freight") else v) for k, v in volume.items()}
    days = list(qs.order_by().values("date").annotate(trips=Count("id"), tonnes=Sum(WEIGHT)).order_by("date"))
    peak = max((r["trips"] for r in days), default=0)
    for r in days:
        r["tonnes"] = _d(r["tonnes"])
        r["width"] = round(r["trips"] * 100 / peak) if peak else 0

    start = timezone.make_aware(datetime.datetime.combine(d_from, datetime.time.min))
    end = timezone.make_aware(datetime.datetime.combine(d_to + datetime.timedelta(days=1), datetime.time.min))
    new = Company.objects.filter(created_at__gte=start, created_at__lt=end).aggregate(
        total=Count("id"), customers=Count("id", filter=Q(is_customer=True)),
        carriers=Count("id", filter=Q(is_carrier=True)),
        sites=Count("id", filter=Q(is_shipper=True) | Q(is_consignee=True)),
    )
    active = {
        "customers": qs.order_by().values(f"{O}customer_id").distinct().count(),
        "carriers": qs.filter(PAID).order_by().values("allocation__carrier_id").distinct().count(),
        "total": Company.objects.filter(blocked_at__isnull=True).count(),
    }
    pending_docs = CompanyDocument.objects.filter(status=CompanyDocument.Status.PENDING)
    queue = {
        "documents": pending_docs.count(),
        "companies_with_docs": pending_docs.order_by().values("company_id").distinct().count(),
        "not_accredited": Company.objects.filter(accreditation=Company.Accreditation.NONE, blocked_at__isnull=True).count(),
    }
    issues = {
        "disputes": Dispute.objects.filter(state__in=Dispute.ACTIVE).count(),
        "disputes_operator": Dispute.objects.filter(state__in=Dispute.WITH_OPERATOR).count(),
        "complaints": FleetComplaint.objects.filter(state__in=FleetComplaint.ACTIVE).count(),
        "site_reports": SiteReport.objects.filter(kind=SiteReport.Kind.MISMATCH, reviewed_at__isnull=True).count(),
    }
    routes = list(qs.order_by().values(f"{O}loading_point__name", f"{O}unloading_point__name")
                  .annotate(trips=Count("id"), tonnes=Sum(WEIGHT), freight=Sum(FREIGHT, filter=PAID))
                  .order_by("-trips", "-tonnes")[:TOP])
    top = routes[0]["trips"] if routes else 0
    routes = [{"route": f"{r[f'{O}loading_point__name']} → {r[f'{O}unloading_point__name']}", "trips": r["trips"],
               "tonnes": _d(r["tonnes"]), "freight": _d(r["freight"]),
               "width": round(r["trips"] * 100 / top) if top else 0} for r in routes]
    return {"volume": volume, "days": days, "revenue": revenue(qs), "new": new, "active": active, "queue": queue,
            "issues": issues, "routes": routes}


def _excel(data, d_from, d_to) -> Export:
    v, rev = data["volume"], data["revenue"]
    summary = [
        ("Період з", d_from, DATE), ("Період по", d_to, DATE),
        ("Рейсів (без скасованих)", v["trips"], INT), ("Доставлено рейсів", v["delivered"], INT),
        ("Перевезено (доставлено), т", v["tonnes"], TONNES), ("Сума фрахту, грн", v["freight"], UAH),
        ("Рейсів своїм транспортом", v["own"], INT),
        ("Дохід платформи, грн", rev["fee"], UAH), ("  з них за фактичною вагою, грн", rev["fee_final"], UAH),
        ("  з них за плановою вагою, грн", rev["fee_planned"], UAH),
        ("Пільгові місяці: рейсів", rev["welcome_trips"], INT), ("Пільгові місяці: тонн", rev["welcome_t"], TONNES),
        ("Пільгові місяці: недоотримано, грн", rev["welcome_foregone"], UAH),
        ("Нових компаній", data["new"]["total"], INT), ("Активних замовників", data["active"]["customers"], INT),
        ("Активних перевізників", data["active"]["carriers"], INT),
        ("Документів на перевірці", data["queue"]["documents"], INT),
        ("Відкритих спорів", data["issues"]["disputes"], INT), ("Скарг на документи ТЗ", data["issues"]["complaints"], INT),
    ]
    return Export("analityka-operator", [
        Sheet("Підсумки", [Col("Показник", width=40), Col("Значення", width=16)], ([k, val] for k, val, _ in summary)),
        Sheet("За днями", [Col("Дата рейсу", DATE), Col("Рейсів", INT), Col("Тонн", TONNES)],
              ([r["date"], r["trips"], r["tonnes"]] for r in data["days"])),
        Sheet("Маршрути", [Col("Маршрут", width=40), Col("Рейсів", INT), Col("Тонн", TONNES), Col("Фрахт, грн", UAH)],
              ([r["route"], r["trips"], r["tonnes"], r["freight"]] for r in data["routes"])),
    ])


def operator_dashboard(request):
    """Сторінка адмінки «Аналітика платформи». Доступ — admin_site.admin_view (лише is_staff)."""
    from django.contrib import admin
    from rest_framework.exceptions import ValidationError

    params = request.GET
    try:
        if params.get("date_from") or params.get("date_to"):
            d_from, d_to = period(params)
        else:
            today = timezone.localdate()
            d_from, d_to = today.replace(day=1), today
        error = ""
    except ValidationError as exc:
        today = timezone.localdate()
        d_from, d_to = today.replace(day=1), today
        error = str(exc.detail.get("detail", exc.detail)) if isinstance(exc.detail, dict) else str(exc.detail)
    data = operator_data(d_from, d_to)
    if params.get("format") == "xlsx":
        return export.xlsx_response(_excel(data, d_from, d_to))
    today = timezone.localdate()
    season_year = today.year if today.month >= 7 else today.year - 1
    quick = [
        ("Тиждень", today - datetime.timedelta(days=6), today),
        ("Місяць", today - datetime.timedelta(days=29), today),
        ("Сезон", datetime.date(season_year, 7, 1), datetime.date(season_year, 10, 31)),
    ]
    context = {
        **admin.site.each_context(request), "title": "Аналітика платформи", "data": data, "error": error,
        "date_from": d_from, "date_to": d_to, "quick": quick,
        "excel_url": f"{reverse('admin-analytics')}?date_from={d_from:%Y-%m-%d}&date_to={d_to:%Y-%m-%d}&format=xlsx",
        "links": {
            "queue": reverse("admin:fleet_attentionqueue_changelist"),
            "docs": reverse("admin:companies_companydocument_changelist") + "?status__exact=pending",
            "disputes": reverse("admin:trips_dispute_changelist"),
            "complaints": reverse("admin:fleet_fleetcomplaint_changelist"),
            "companies": reverse("admin:companies_company_changelist"),
            "trips": reverse("admin:trips_trip_changelist"),
            "tariffs": reverse("admin:billing_companytariff_changelist"),
        },
    }
    return TemplateResponse(request, "admin/analytics.html", context)
