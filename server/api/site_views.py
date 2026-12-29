"""Склади: кнопки на своїй точці й прогноз машин для одержувача (хвиля Д-1).

- POST trips/<id>/site-report/ — «Машина не відповідає ТТН» (відправник чи одержувач), «Затримка
  відвантаження» (відправник), «Відмовити в прийманні» (одержувач). Правила — trips/services.py,
  видимість — access.visible_site_reports / sees_site_report_author.
- GET site-reports/<id>/photo/ — фото з повідомлення тим, хто бачить саме повідомлення.
- GET trips/forecast/ — одержувачу: скільки машин заплановано до нього на кожен день, без номерів і водіїв
  (вимога Сергія: склад вивантаження бачить машини поштучно лише після завантаження).
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from companies import roles as perm
from notifications import events as notify
from trips import services as trip_services
from trips.models import SiteReport, Trip

from . import access, serializers as s
from .actions import validation_errors
from .driver_views import _check_photo
from .media_views import serve_file

K, R = SiteReport.Kind, SiteReport.Role

# вид повідомлення → від імені яких ролей його можна подати (у порядку вибору за замовчуванням)
KIND_ROLES = {
    K.MISMATCH: [R.SHIPPER, R.CONSIGNEE],
    K.LOADING_DELAY: [R.SHIPPER],
    K.REFUSAL: [R.CONSIGNEE],
}


def _role_for(kind: str, roles: set[str], trip: Trip, wanted: str | None) -> str:
    allowed = [r for r in KIND_ROLES[kind] if r in roles]
    if not allowed:
        raise PermissionDenied("Цю дію робить склад рейсу: вантажовідправник чи вантажоодержувач.")
    if wanted in allowed:
        return wanted
    if len(allowed) > 1:  # і відправник, і одержувач (напр. перевантаження між своїми складами)
        return R.SHIPPER if trip.departed_loading_at is None else R.CONSIGNEE
    return allowed[0]


def _ready_at(value):
    if not value:
        return None
    dt = parse_datetime(str(value))
    if dt is None:
        raise ValidationError("Час готовності — у форматі дата й час.")
    return timezone.make_aware(dt) if timezone.is_naive(dt) else dt


@api_view(["POST"])
@validation_errors
def site_report(request, pk):
    access.require_writable(request.user)
    access.require(request.user, perm.TRIPS)
    trip = get_object_or_404(access.trips(request.user).select_related("allocation__order"), pk=pk)
    data = request.data
    kind = str(data.get("kind") or "")
    if kind not in KIND_ROLES:
        raise ValidationError("Невідома дія.")
    role = _role_for(kind, access.trip_roles(request.user, trip), trip, data.get("role"))
    o = trip.order
    company = o.shipper if role == R.SHIPPER else trip.cur_consignee
    access.require_not_blocked(company)
    photo = request.FILES.get("photo")
    if photo:
        _check_photo(photo)
    with transaction.atomic():
        report = trip_services.create_site_report(
            trip, kind, role, company, str(data.get("reason") or ""), str(data.get("note") or ""),
            photo=photo, ready_at=_ready_at(data.get("ready_at")), user=request.user,
        )
        notify.site_report(report, request.user)
    trip.refresh_from_db()
    return Response(s.TripDetailSerializer(trip, context={"request": request}).data)


@api_view(["GET"])
def site_report_photo(request, pk):
    report = get_object_or_404(SiteReport.objects.select_related("trip__allocation__order"), pk=pk)
    trip = report.trip
    if not access.trips(request.user).filter(pk=trip.pk).exists() \
            or not access.visible_site_reports(request.user, trip).filter(pk=report.pk).exists():
        return Response({"detail": "Не знайдено."}, status=404)
    return serve_file(report.photo)


FORECAST_DAYS = 7


@api_view(["GET"])
def trips_forecast(request):
    """Прогноз для складу одержувача: дата, точка вивантаження, кількість машин і плановий обсяг —
    рейси, що ще не завантажені (заплановані й на завантаженні), на сьогодні й 6 днів наперед."""
    ids = access.company_ids(request.user)
    today = timezone.localdate()
    # переадресація: одержувач і точка — поточні (рейсу, якщо їх змінено, інакше замовлення)
    trips = (
        Trip.objects.filter(
            Trip.consignee_q(ids), departed_loading_at__isnull=True,
            status__in=[Trip.Status.PLANNED, Trip.Status.LOADING],
            date__gte=today, date__lt=today + datetime.timedelta(days=FORECAST_DAYS),
        )
        .select_related("allocation__order__unloading_point", "unloading_point_override")
    )
    groups = {}
    for t in trips:
        p = t.cur_unloading_point
        g = groups.setdefault((t.date, p.pk), {"date": t.date, "point": {"id": p.pk, "name": p.name},
                                               "trips": 0, "planned_t": Decimal(0)})
        g["trips"] += 1
        g["planned_t"] += t.planned_t or 0
    return Response(sorted(groups.values(), key=lambda g: (g["date"], g["point"]["name"])))
