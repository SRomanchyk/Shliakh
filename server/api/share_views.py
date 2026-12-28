"""«Поділитися трекінгом» з кабінету (П-6).

Замовник, вантажовідправник чи вантажоодержувач рейсу бере публічне посилання `/t/<код>/` для
стороннього складу чи диспетчера: там видно машину на карті, ETA й статус, без телефонів і
персональних даних водія. Посилання видаємо лише тоді, коли трекінг справді видно
(завантаження, в дорозі, розвантаження). Повторний запит повертає те саме посилання.
"""

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from audit.services import log
from companies import roles as perm
from tracking.models import ShareLink
from tracking.services import VISIBLE, share_link

from . import access
from .actions import validation_errors

def _sharer_company(user, trip):
    """Своя компанія, що є в рейсі замовником, відправником чи одержувачем (у такому порядку)."""
    ids = access.company_ids(user)
    o = trip.order
    for company_id, company in ((o.customer_id, o.customer), (o.shipper_id, o.shipper),
                                (o.consignee_id, o.consignee)):
        if company_id in ids:
            return company
    return None


@api_view(["GET", "POST"])
@validation_errors
def trip_share(request, pk):
    """GET — наявне посилання (або порожньо); POST — створити чи повернути наявне."""
    trip = get_object_or_404(
        access.trips(request.user).select_related("allocation__order__customer", "allocation__order__shipper",
                                                  "allocation__order__consignee"),
        pk=pk,
    )
    company = _sharer_company(request.user, trip)
    if company is None:
        raise PermissionDenied("Поділитися трекінгом може замовник, вантажовідправник чи вантажоодержувач рейсу.")
    if request.method == "GET":
        link = ShareLink.objects.filter(trip=trip).first()
        return Response({"path": link.path if link and trip.status in VISIBLE else None,
                         "can_share": trip.status in VISIBLE})
    access.require(request.user, perm.TRIPS)
    if trip.status not in VISIBLE:
        raise PermissionDenied("Трекінгом можна поділитися від прибуття на завантаження до кінця розвантаження.")
    existed = ShareLink.objects.filter(trip=trip).exists()
    link = share_link(trip)
    if not existed:
        log(request.user, "share_link", trip, f"Створено публічне посилання на трекінг рейсу {trip.ttn_number}.",
            company=company)
    return Response({"path": link.path, "can_share": True})
