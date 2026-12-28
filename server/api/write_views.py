"""Внесення й зміна своїх даних з кабінету (рішення Сергія 28.12.2026).

Перевізник — тягачі, причепи, водії й прив'язки з періодами (А-1 … А-4); відправник і
одержувач — свої точки (В-1, О-1); кожна компанія — свої реквізити (С-1).

Бізнес-правила живуть у моделях (`full_clean`: держномер, VIN, категорії, перетин періодів…).
Тут — лише хто діє і що можна змінювати. Чужий запис для користувача не існує → 404.
Кожна зміна пишеться в журнал (ОП-5) з компанією, чиїх даних вона стосується.
"""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from audit.services import log
from notifications import events as notify
from companies import roles as perm
from companies.models import Company
from companies.validators import validate_scan
from fleet.models import Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling
from points.models import Point
from trips.models import Trip

from . import access, serializers as s
from .actions import acting_company, validation_errors
from .media_views import serve_file

PARSERS = [JSONParser, MultiPartParser, FormParser]
TRUE = {"1", "true", "on", "yes", "так"}


# --- Спільне: перенесення полів із запиту в запис ------------------------------------------

def _apply(obj, request, fields, files=(), normalize=None) -> list[str]:
    """Записати в obj лише ті поля, що прийшли в запиті. Повертає назви змінених полів
    (людською мовою, для журналу). Перевірку робить full_clean моделі."""
    data = request.data
    before = {f: getattr(obj, f) for f in fields}
    for name in fields:
        if name not in data:
            continue
        field = obj._meta.get_field(name)
        value = data.get(name)
        if isinstance(field, models.BooleanField):
            value = value if isinstance(value, bool) else str(value).strip().lower() in TRUE
        elif isinstance(value, str):
            value = value.strip()
            if isinstance(field, models.DecimalField):
                value = value.replace(",", ".")
            if normalize and name in normalize:
                value = normalize[name](value)
            if value == "" and field.null:
                value = None
        elif value is None and not field.null:
            value = ""
        setattr(obj, name, value)
    uploaded = []
    for name in files:
        file = request.FILES.get(name)
        if not file:
            continue
        try:
            validate_scan(file)  # PDF/JPG/PNG до 10 МБ
        except ValidationError as e:
            raise ValidationError({name: e.messages}) from e
        setattr(obj, name, file)
        uploaded.append(name)
    obj.full_clean()
    label = lambda f: str(obj._meta.get_field(f).verbose_name)  # noqa: E731
    changed = [label(f) for f in fields if getattr(obj, f) != before[f]]
    return changed + [label(f) for f in uploaded]


def _changes_text(obj, changed: list[str]) -> str:
    activity = ""
    if "в роботі" in changed or "працює" in changed:
        activity = " Повернуто в роботу." if obj.is_active else " Виведено з експлуатації."
    return f"Змінено: {', '.join(changed)}.{activity}"


def _save_and_log(request, obj, company, *, created: bool, changed: list[str], noun: str):
    with transaction.atomic():
        obj.save()
        if created:
            log(request.user, "created", obj, f"Додано {noun}: {obj}", company=company)
        elif changed:
            log(request.user, "changed", obj, f"{noun.capitalize()} {obj}. {_changes_text(obj, changed)}",
                company=company)


def _done(serializer_class, obj, request, created: bool):
    data = serializer_class(obj, context={"request": request}).data
    return Response(data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


# --- Автопарк: тягачі, причепи, водії (А-1 … А-3) ------------------------------------------

VEHICLE_FIELDS = [
    "make_model", "plate", "year", "reg_cert_number", "ownership", "ownership_doc", "ownership_valid_to",
    "is_active",
]
VEHICLE_FILES = ["reg_cert_scan", "ownership_scan"]

FLEET = {
    # вид: (модель, функція доступу, поля, файли, серіалізатор, назва в журналі)
    "tractors": (Tractor, access.tractors, VEHICLE_FIELDS + ["vin"], VEHICLE_FILES, s.TractorSerializer, "тягач"),
    "trailers": (Trailer, access.trailers, VEHICLE_FIELDS + ["kind", "body", "capacity_t", "volume_m3", "vin"],
                 VEHICLE_FILES, s.TrailerSerializer, "причіп"),
    "drivers": (Driver, access.drivers, [
        "last_name", "first_name", "middle_name", "phone", "license_number", "license_categories",
        "license_valid_to", "medical_valid_to", "is_active",
    ], ["license_scan"], s.DriverSerializer, "водія"),
}


# Рейси, що тримають машину чи водія: ще не почалися (з датою від сьогодні) або вже в дорозі
BUSY_STATUSES = [Trip.Status.PLANNED, *Trip.ACTIVE]


def _busy_trips(obj, today):
    """Незавершені рейси, на які призначено цей тягач, причіп чи водія."""
    field = {Tractor: "tractor", Trailer: "trailer", Driver: "driver"}[type(obj)]
    return (
        Trip.objects.filter(**{field: obj}, status__in=BUSY_STATUSES)
        .filter(models.Q(date__gte=today) | models.Q(status__in=Trip.ACTIVE))
        .order_by("date", "ttn_number")
    )


def _open_links(obj):
    """Прив'язки, які ще діють сьогодні або почнуться пізніше."""
    if isinstance(obj, Tractor):
        return [obj.driver_assignments.all(), obj.trailer_couplings.all()]
    if isinstance(obj, Trailer):
        return [obj.couplings.all()]
    return [obj.assignments.all()]


def _retire(request, obj) -> list[str]:
    """Виведення з роботи (рішення Сергія 28.12.2026, п. 10): відкриті прив'язки закриваються
    сьогоднішнім днем (дати включно — сьогодні ще діє), майбутні скасовуються. Якщо на машину
    чи водія вже призначено незавершені рейси — виводити не можна, доки їх не переназначать."""
    today = timezone.localdate()
    busy = list(_busy_trips(obj, today).values_list("ttn_number", flat=True))
    if busy:
        raise ValidationError(
            f"Не можна вивести з роботи: {obj} призначено на незавершені рейси (ТТН {', '.join(busy)}). "
            "Спершу призначте на них іншу машину чи водія або скасуйте рейси."
        )
    done = []
    for qs in _open_links(obj):
        for link in qs.select_related("tractor").filter(models.Q(date_to__isnull=True) | models.Q(date_to__gt=today)):
            if link.date_from > today:
                done.append(f"скасовано майбутню {link}")
                link.delete()
            else:
                link.date_to = today
                link.save(update_fields=["date_to"])
                done.append(f"закрито {link}")
    return done


def _fleet_save(request, kind: str, pk=None):
    model, scope, fields, files, serializer, noun = FLEET[kind]
    access.require(request.user, perm.FLEET)
    if pk is None:
        carrier = acting_company(request.user, "carrier", request.data.get("carrier"))
        obj = model(carrier=carrier)
        was_active = False
    else:
        obj = get_object_or_404(scope(request.user), pk=pk)
        was_active = obj.is_active
    changed = _apply(obj, request, fields, files)
    with transaction.atomic():
        closed = _retire(request, obj) if was_active and not obj.is_active else []
        _save_and_log(request, obj, obj.carrier, created=pk is None, changed=changed, noun=noun)
        if closed:
            log(request.user, "changed", obj, f"Виведено з роботи — прив'язки: {'; '.join(closed)}.",
                company=obj.carrier)
    return _done(serializer, obj, request, created=pk is None)


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def fleet_create(request, kind):
    """Новий тягач, причіп або водій свого автопарку."""
    return _fleet_save(request, kind)


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def fleet_update(request, kind, pk):
    """Зміна запису; «вивести з експлуатації» — is_active=0 (запис не видаляється)."""
    return _fleet_save(request, kind, pk)


@api_view(["GET"])
def fleet_scan(request, kind, pk, field):
    """Скан-копія документа ТЗ чи водія — лише своєму перевізнику."""
    if kind not in FLEET or field not in FLEET[kind][3]:
        raise Http404
    obj = get_object_or_404(FLEET[kind][1](request.user), pk=pk)
    return serve_file(getattr(obj, field))


# --- Прив'язки з періодами (А-4) -----------------------------------------------------------

LINKS = {
    # вид: (модель, функція доступу, друга сторона, її функція доступу, серіалізатор, назва)
    "driver-assignments": (DriverAssignment, access.driver_assignments, "driver", access.drivers,
                           s.DriverAssignmentSerializer, "водія на тягачі"),
    "trailer-couplings": (TrailerCoupling, access.trailer_couplings, "trailer", access.trailers,
                          s.TrailerCouplingSerializer, "причіп на тягачі"),
}
PERIOD_FIELDS = ["date_from", "date_to", "note"]


def _own(request, field: str, scope, label: str):
    """Тягач, водій чи причіп зі свого автопарку, що працює. Чужий — так само «не знайдено»."""
    value = str(request.data.get(field) or "")
    obj = scope(request.user).filter(pk=int(value)).first() if value.isdigit() else None
    if obj is None:
        raise ValidationError({field: f"Оберіть {label} зі свого автопарку."})
    if not obj.is_active:
        raise ValidationError({field: f"{obj} виведено з експлуатації."})
    return obj


def _link_save(request, kind: str, pk=None):
    model, scope, side, side_scope, serializer, noun = LINKS[kind]
    access.require(request.user, perm.FLEET)
    if pk is None:
        tractor = _own(request, "tractor", access.tractors, "тягач")
        other = _own(request, side, side_scope, "водія" if side == "driver" else "причіп")
        obj = model(tractor=tractor, **{side: other})
    else:
        obj = get_object_or_404(scope(request.user).select_related("tractor", side), pk=pk)
    changed = _apply(obj, request, PERIOD_FIELDS)
    # Відкриті прив'язки, які модель закриє днем раніше (зміна водія «одним рухом»)
    closing = [str(c) for f in obj.exclusive_sides for c in obj._to_close(f).select_related("tractor", side)]
    _save_and_log(request, obj, obj.tractor.carrier, created=pk is None, changed=changed, noun=noun)
    if closing:
        log(request.user, "changed", obj, f"Автоматично закрито попередні прив'язки: {'; '.join(closing)}",
            company=obj.tractor.carrier)
    return _done(serializer, obj, request, created=pk is None)


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def link_create(request, kind):
    """Водій на тягач або причіп до тягача на період «з … по …» (порожнє «по» — діє досі)."""
    return _link_save(request, kind)


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def link_update(request, kind, pk):
    """Зміна дат чи примітки (напр. закрити прив'язку датою «по»). Тягач і водія не міняємо —
    для цього створюють нову прив'язку."""
    return _link_save(request, kind, pk)


# --- Точки відправника й одержувача (В-1, О-1) ---------------------------------------------

POINT_FIELDS = [
    "name", "kind", "use", "address", "lat", "lng", "entrance_note", "hours", "ramps", "has_scales",
    "scales_max_t", "contact_name", "contact_phone", "queue_required", "is_active",
]


def _point_company(user, wanted=None) -> Company:
    """Своя компанія з роллю відправника чи одержувача."""
    qs = access.companies(user).filter(models.Q(is_shipper=True) | models.Q(is_consignee=True))
    if str(wanted or "").isdigit():
        qs = qs.filter(pk=int(wanted))
    company = qs.order_by("name").first()
    if company is None:
        raise PermissionDenied("Точки додають вантажовідправник і вантажоодержувач.")
    return company


def _point_save(request, pk=None):
    access.require(request.user, perm.POINTS)
    if pk is None:
        obj = Point(company=_point_company(request.user, request.data.get("company")))
    else:
        obj = get_object_or_404(access.points(request.user), pk=pk)
    changed = _apply(obj, request, POINT_FIELDS)
    _save_and_log(request, obj, obj.company, created=pk is None, changed=changed, noun="точку")
    return _done(s.PointSerializer, obj, request, created=pk is None)


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def point_create(request):
    return _point_save(request)


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def point_update(request, pk):
    return _point_save(request, pk)


# --- Реквізити компанії (С-1) --------------------------------------------------------------

COMPANY_FIELDS = ["legal_address", "phone", "email", "iban", "bank_name", "is_vat_payer", "vat_number"]
COMPANY_NAME_FIELDS = ["legal_form", "name"]  # дозволено, але оператор має це бачити


@api_view(["POST"])
@parser_classes(PARSERS)
@validation_errors
def company_update(request, pk):
    """Реквізити своєї компанії. Код ЄДРПОУ, ролі й акредитацію тут не змінюють.
    Змінює лише адміністратор компанії; колеги отримують сповіщення (рішення 28.12.2026 після хвилі В-1):
    підмінений IBAN — найпростіший спосіб украсти гроші, тож про зміну мають знати всі."""
    company = get_object_or_404(access.companies(request.user), pk=pk)
    access.require(request.user, perm.REQUISITES)
    old_title = str(company)
    changed = _apply(company, request, COMPANY_FIELDS + COMPANY_NAME_FIELDS,
                     normalize={"iban": lambda v: v.replace(" ", "").upper()})
    if company.is_vat_payer and not company.vat_number:
        raise ValidationError({"vat_number": "Платник ПДВ має вказати ІПН."})
    if not company.is_vat_payer:
        company.vat_number = ""
    renamed = str(company) != old_title
    with transaction.atomic():
        company.save()
        if renamed:
            log(request.user, "company_renamed", company,
                f"Компанія змінила назву: {old_title} → {company}. Перевірте за ЄДР.", company=company)
        other = [c for c in changed if c not in ("форма", "назва")]
        if other:
            log(request.user, "company_changed", company, f"Реквізити: змінено {', '.join(other)}.",
                company=company)
        if changed:
            notify.requisites_changed(company, changed, request.user)
    return Response(s.CompanySerializer(company).data)
