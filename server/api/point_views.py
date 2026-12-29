"""Спільний довідник точок у кабінеті (хвиля Д-1, рішення 28.12.2026).

- «Мої точки» (`GET points/`, views.PointViewSet) — де компанія власник або пов'язана: додала, користувалася в замовленні,
  додала до своїх. Це ж коло для зміни: чужа точка для зміни не існує (404).
- Довідник (`GET points/catalog/`) — пошук по всіх точках; контакт бачать лише акредитовані.
- Додати точку — з перевіркою дублікатів: та сама адреса → не створюємо, пропонуємо наявну;
  ближче за POINT_DUPLICATE_RADIUS_M (300 м) → питаємо «це інший склад?».
- Змінює власник (а поки власника немає і точку не перевірено — компанія, що її додала).
  Інші — «Запропонувати виправлення». «Це мій склад» — заявка, яку підтверджує оператор.
- Довідник КАТОТТГ (`GET territories/`) — область → громада → населений пункт.
"""

import json

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from audit.services import log
from companies import roles as perm
from companies.models import Company
from points import services as point_services
from points.models import Point, PointClaim, PointCorrection, PointLink, Territory, find_duplicates
from queues import services as queue_services  # два потоки черги

from . import access, serializers as s
from .actions import validation_errors
from .media_views import serve_file
from .write_views import PARSERS, TRUE, _apply, _changes_text

POINT_FIELDS = [
    "name", "kind", "use", "street", "building", "lat", "lng", "entrance_note", "hours", "schedule",
    "ramps", "has_scales", "scales_max_t", "contact_name", "contact_phone", "is_active", "title_doc_kind",
]
# Два потоки черги: налаштування черги — у полі flows {"unloading": {...}, "loading": {...}} (queues.services).
# Старі плоскі поля (одним набором для обох потоків) ще приймаються — для сумісності.
LEGACY_QUEUE_FIELDS = ("throughput_per_hour", "queue_mode", "queue_required")
CATALOG_LIMIT = 100
NOT_EDITABLE = ("Змінює точку лише власник складу або оператор платформи. "
                "Натисніть «Запропонувати виправлення» — власник побачить вашу пропозицію.")


def _with_relations(qs):
    return qs.select_related("settlement__parent__parent__parent", "company").prefetch_related(
        "links", "claims", "queue_flows", Prefetch("corrections", queryset=PointCorrection.objects.only("id", "point_id", "status")),
    )


def _context(request, **extra):
    accredited = access.companies(request.user).exclude(accreditation=Company.Accreditation.NONE).exists()
    return {"request": request, "company_ids": access.company_ids(request.user), "contacts": accredited, **extra}


def _my_company(user, *, roles=True) -> Company:
    """Компанія користувача; roles — лише з роллю відправника чи одержувача (вони працюють зі складами)."""
    qs = access.companies(user)
    if roles:
        qs = qs.filter(Q(is_shipper=True) | Q(is_consignee=True))
    company = qs.order_by("name").first()
    if company is None:
        raise PermissionDenied("Точки додають вантажовідправник і вантажоодержувач." if roles
                               else "Потрібен доступ до компанії.")
    access.require_not_blocked(company)
    return company


def _settlement(value):
    if value in (None, ""):
        return None
    try:
        t = Territory.objects.get(pk=int(value))
    except (Territory.DoesNotExist, TypeError, ValueError):
        raise ValidationError({"settlement": "Оберіть населений пункт зі списку."}) from None
    if not t.is_settlement:
        raise ValidationError({"settlement": "Оберіть населений пункт (місто, селище чи село)."})
    return t


def _parse_schedule(value):
    if isinstance(value, str):
        try:
            return json.loads(value) if value.strip() else {}
        except ValueError:
            raise ValidationError({"schedule": "Графік не прочитано. Заповніть дні тижня ще раз."}) from None
    return value


def _duplicates_payload(found):
    return [{
        "id": p.id, "name": p.name, "address": p.address, "lat": p.lat, "lng": p.lng,
        "verified": p.is_verified, "owner_name": str(p.company) if p.company_id else "",
        "reason": reason, "reason_display": "та сама адреса" if reason == "address" else "поруч (до 300 м)",
    } for p, reason in found]


# --- Перегляд -----------------------------------------------------------------------------------

@api_view(["GET"])
def catalog(request):
    """Пошук у спільному довіднику: q (назва, адреса), oblast, settlement, use, verified=1."""
    if not access.company_ids(request.user):
        raise PermissionDenied("Потрібен доступ до компанії.")
    qs = Point.objects.all()
    q = (request.query_params.get("q") or "").strip()
    for word in q.split()[:5]:
        qs = qs.filter(Q(name__icontains=word) | Q(address__icontains=word) | Q(settlement__name__icontains=word))
    if str(request.query_params.get("settlement", "")).isdigit():
        qs = qs.filter(settlement_id=int(request.query_params["settlement"]))
    if str(request.query_params.get("oblast", "")).isdigit():
        oblast = int(request.query_params["oblast"])
        qs = qs.filter(Q(settlement_id=oblast) | Q(settlement__parent__parent__parent_id=oblast)
                       | Q(settlement__parent__parent__parent__parent_id=oblast))
    use = request.query_params.get("use")
    if use in (Point.Use.LOADING, Point.Use.UNLOADING):
        qs = qs.filter(use__in=[use, Point.Use.BOTH])
    if request.query_params.get("verified") in TRUE:
        qs = qs.filter(verification=Point.Verification.VERIFIED)
    if request.query_params.get("all") not in TRUE:
        qs = qs.filter(is_active=True)
    qs = _with_relations(qs).order_by("name", "id")
    total = qs.count()
    items = s.PointSerializer(qs[:CATALOG_LIMIT], many=True, context=_context(request)).data
    return Response({"count": total, "limit": CATALOG_LIMIT, "results": items})


@api_view(["GET"])
def duplicates(request):
    """Перевірка перед збереженням: чи немає вже цього складу в довіднику."""
    if not access.company_ids(request.user):
        raise PermissionDenied("Потрібен доступ до компанії.")
    p = request.query_params
    try:
        found = find_duplicates(
            settlement_id=int(p["settlement"]) if str(p.get("settlement", "")).isdigit() else None,
            street=p.get("street", ""), building=p.get("building", ""),
            lat=p.get("lat") or None, lng=p.get("lng") or None,
            exclude_pk=int(p["exclude"]) if str(p.get("exclude", "")).isdigit() else None,
        )
    except (ValueError, ArithmeticError):
        found = []
    return Response({"duplicates": _duplicates_payload(found)})


@api_view(["GET"])
def territories(request):
    """КАТОТТГ для вибору адреси.
    ?level=1 — області; ?oblast=ID — громади області; ?parent=ID — що входить (у громаді — населені пункти);
    ?q=текст[&oblast=ID] — пошук населеного пункту за назвою (до 30)."""
    p = request.query_params
    qs = Territory.objects.select_related("parent__parent__parent")
    if p.get("q"):
        qs = qs.filter(category__in=Territory.SETTLEMENTS, name__istartswith=p["q"].strip())
        if str(p.get("oblast", "")).isdigit():
            o = int(p["oblast"])
            qs = qs.filter(Q(pk=o) | Q(parent__parent__parent_id=o) | Q(parent__parent__parent__parent_id=o))
        return Response(s.TerritorySerializer(qs.order_by("name")[:30], many=True).data)
    if str(p.get("oblast", "")).isdigit():
        qs = qs.filter(category=Territory.Category.HROMADA, parent__parent_id=int(p["oblast"]))
    elif str(p.get("parent", "")).isdigit():
        qs = qs.filter(parent_id=int(p["parent"]))
    else:
        qs = qs.filter(level=1)
    return Response(s.TerritorySerializer(qs.order_by("name"), many=True).data)


# --- Додати й змінити ------------------------------------------------------------------------

def _flows_data(data):
    """Потоки черги з запиту: JSON-рядок (форма з файлом) чи об'єкт; або старі плоскі поля → обидва потоки."""
    if "flows" in data:
        value = data.get("flows")
        if isinstance(value, str):
            try:
                value = json.loads(value) if value.strip() else {}
            except ValueError:
                raise ValidationError({"flows": "Налаштування черги не прочитано. Заповніть їх ще раз."}) from None
        return value if isinstance(value, dict) else {}
    legacy = {k: data.get(k) for k in LEGACY_QUEUE_FIELDS if k in data}
    if legacy:
        return {side: dict(legacy) for side in ("loading", "unloading")}
    return {}


def _apply_point(point, request):
    """Поля точки й потоки черги з запиту. Повертає (що змінилося, чи змінено адресу, потоки до збереження)."""
    data = request.data
    before_address = {f: getattr(point, f if f != "settlement" else "settlement_id") for f in Point.ADDRESS_FIELDS}
    changed = []
    if "settlement" in data:
        t = _settlement(data.get("settlement"))
        if (t.pk if t else None) != point.settlement_id:
            point.settlement = t
            changed.append("населений пункт")
    errors = {}
    if point.pk is None and not point.settlement_id:
        errors["settlement"] = ["Оберіть населений пункт (область → громада → населений пункт)."]
    try:
        changed += _apply(point, request, POINT_FIELDS, files=["title_doc_scan"],
                          normalize={"schedule": _parse_schedule})
    except ValidationError as e:
        errors.update(e.message_dict if hasattr(e, "error_dict") else {"__all__": e.messages})
    flows = []
    try:
        flow_changes, flows = queue_services.prepare_flows(point, _flows_data(data))
        changed += flow_changes
    except ValidationError as e:
        errors.update(e.message_dict if hasattr(e, "error_dict") else {"flows": e.messages})
    if errors:
        raise ValidationError(errors)
    address_changed = any(
        getattr(point, f if f != "settlement" else "settlement_id") != before_address[f] for f in Point.ADDRESS_FIELDS
    )
    return changed, address_changed, flows


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def point_create(request):
    access.require(request.user, perm.POINTS)
    company = _my_company(request.user)
    point = Point(added_by=company, created_by=request.user)
    i_own = str(request.data.get("i_own", "")).lower() in TRUE
    if i_own:
        point.company = company
    _, _, flows = _apply_point(point, request)

    found = find_duplicates(settlement_id=point.settlement_id, street=point.street, building=point.building,
                            lat=point.lat, lng=point.lng)
    same_address = any(reason == "address" for _, reason in found)
    confirmed = str(request.data.get("confirm_new", "")).lower() in TRUE
    if found and (same_address or not confirmed):
        detail = ("Ця адреса вже є в довіднику. Оберіть наявну точку й додайте її до своїх."
                  if same_address else
                  "Поруч уже є точка. Якщо це той самий склад — оберіть її; якщо інший — підтвердьте.")
        return Response({"detail": detail, "duplicates": _duplicates_payload(found), "can_confirm": not same_address},
                        status=status.HTTP_409_CONFLICT)

    with transaction.atomic():
        point.save()
        queue_services.commit_flows(point, flows)
        PointLink.ensure(point, company, PointLink.Source.OWNER if i_own else PointLink.Source.ADDED)
        log(request.user, "created", point, f"Додано точку: {point}" + (" (наш склад)" if i_own else ""),
            company=company)
    data = s.PointSerializer(_with_relations(Point.objects.all()).get(pk=point.pk), context=_context(request)).data
    return Response(data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def point_update(request, pk):
    access.require(request.user, perm.POINTS)
    point = get_object_or_404(access.points(request.user), pk=pk)
    ids = access.company_ids(request.user)
    if not point.can_edit(ids):
        raise PermissionDenied(NOT_EDITABLE)
    company = Company.objects.get(pk=point.company_id or point.added_by_id)
    access.require_not_blocked(company)
    changed, address_changed, flows = _apply_point(point, request)
    if address_changed and point.is_verified:
        point_services.unverify(point, reason="Адресу чи мітку змінено — потрібна нова перевірка оператором.")
        changed.append("перевірку знято")
    with transaction.atomic():
        point.save()
        queue_services.commit_flows(point, flows)
        if changed:
            log(request.user, "changed", point, f"Точку {point}. {_changes_text(point, changed)}", company=company)
    data = s.PointSerializer(_with_relations(Point.objects.all()).get(pk=point.pk), context=_context(request)).data
    return Response(data)


@api_view(["GET"])
def point_title_doc(request, pk):
    """Скан документа на об'єкт — лише власнику (і оператору в адмінці)."""
    point = get_object_or_404(Point, pk=pk, company_id__in=access.company_ids(request.user))
    return serve_file(point.title_doc_scan)


# --- Мої точки, «Це мій склад», виправлення ---------------------------------------------------

@api_view(["POST"])
@validation_errors
def point_link(request, pk):
    """«Працюємо з цією точкою» — додати до своїх точок (у форму замовлення й на свою карту)."""
    access.require(request.user, perm.POINTS)
    company = _my_company(request.user, roles=False)
    point = get_object_or_404(Point, pk=pk)
    PointLink.ensure(point, company, PointLink.Source.MANUAL)
    return Response({"ok": True})


@api_view(["POST"])
@validation_errors
def point_unlink(request, pk):
    """Прибрати зі своїх точок. Зв'язок через замовлення чи власність лишається (його не прибирають)."""
    access.require(request.user, perm.POINTS)
    deleted, _ = PointLink.objects.filter(point_id=pk, company_id__in=access.company_ids(request.user),
                                          source=PointLink.Source.MANUAL).delete()
    if not deleted:
        raise ValidationError("Цю точку не можна прибрати: ви її власник, додали її або працювали з нею в замовленнях.")
    return Response({"ok": True})


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def point_claim(request, pk):
    """«Це мій склад»: заявка оператору з документом права власності чи оренди."""
    access.require(request.user, perm.POINTS)
    company = _my_company(request.user)
    point = get_object_or_404(Point, pk=pk)
    if point.company_id == company.id:
        raise ValidationError("Ви вже власник цієї точки.")
    if PointClaim.objects.filter(point=point, company=company, status=PointClaim.Status.PENDING).exists():
        raise ValidationError("Заявку вже подано, чекайте рішення оператора.")
    claim = PointClaim(point=point, company=company, requested_by=request.user,
                       title_doc_kind=(request.data.get("title_doc_kind") or "").strip(),
                       note=(request.data.get("note") or "").strip()[:500])
    file = request.FILES.get("title_doc_scan")
    if file:
        claim.title_doc_scan = file
    claim.full_clean()
    with transaction.atomic():
        claim.save()
        PointLink.ensure(point, company, PointLink.Source.MANUAL)
        log(request.user, "point_claimed", point, f"Заявка «Це мій склад»: {point}", company=company)
    return Response({"ok": True, "status": claim.status}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@validation_errors
def point_suggest(request, pk):
    """Запропонувати виправлення: бачать власник і оператор."""
    company = _my_company(request.user, roles=False)
    point = get_object_or_404(Point, pk=pk)
    text = " ".join(str(request.data.get("text") or "").split())
    if len(text) < 5:
        raise ValidationError({"text": "Опишіть, що саме неправильно (адреса, мітка, контакт, графік)."})
    c = PointCorrection(point=point, company=company, author=request.user, text=text[:1000])
    c.full_clean()
    c.save()
    log(request.user, "point_correction", point, f"Пропозиція виправлення точки {point}", company=company)
    return Response(s.PointCorrectionSerializer(c).data, status=status.HTTP_201_CREATED)


@api_view(["GET"])
def point_corrections(request, pk):
    """Власник (чи хто може змінювати) бачить усі пропозиції; інші — лише від своєї компанії."""
    ids = access.company_ids(request.user)
    point = get_object_or_404(Point, pk=pk)
    qs = point.corrections.select_related("company")
    if not point.can_edit(ids):
        qs = qs.filter(company_id__in=ids)
    return Response(s.PointCorrectionSerializer(qs, many=True).data)


@api_view(["POST"])
@validation_errors
def correction_resolve(request, pk):
    access.require(request.user, perm.POINTS)
    c = get_object_or_404(PointCorrection.objects.select_related("point"), pk=pk)
    if not c.point.can_edit(access.company_ids(request.user)):
        raise Http404
    point_services.resolve_correction(c, request.user, str(request.data.get("status") or ""),
                                      str(request.data.get("reply") or "").strip())
    return Response(s.PointCorrectionSerializer(c).data)
