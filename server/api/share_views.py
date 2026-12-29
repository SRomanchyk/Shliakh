"""«Поділитися трекінгом» з кабінету (П-6).

Замовник, вантажовідправник чи вантажоодержувач рейсу бере публічне посилання `/t/<код>/` для
стороннього складу чи диспетчера: там видно машину на карті, ETA й статус, без телефонів і
персональних даних водія. Нове посилання видаємо лише тоді, коли трекінг справді видно
(завантаження, в дорозі, розвантаження). Повторний запит повертає те саме посилання.

Посилання гасне само через 3 дні після доставки чи скасування рейсу (`ShareLink.is_expired`), а
відкликати його можна будь-коли (DELETE): старий код перестає діяти, потім можна створити нове.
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
    """Своя компанія, що є в рейсі замовником, відправником чи одержувачем (у такому порядку).
    Відправник — лише доки машина не виїхала від нього (після виїзду він її на карті не бачить)."""
    ids = access.company_ids(user)
    o = trip.order
    shipper_id = o.shipper_id if trip.departed_loading_at is None else None
    for company_id, company in ((o.customer_id, o.customer), (shipper_id, o.shipper),
                                (trip.cur_consignee_id, trip.cur_consignee)):
        if company_id in ids:
            return company
    return None


def _state(trip, link, user):
    """Що показати в картці рейсу: діюче посилання (або None), до коли діє, чи можна створити нове."""
    live = link if link is not None and not link.is_expired() else None
    expires = live.expires_at() if live else None
    return {
        "path": live.path if live else None,
        "expires_at": expires,
        "can_share": trip.status in VISIBLE and access.can(user, perm.TRIPS),
        "can_revoke": live is not None and access.can(user, perm.TRIPS),
    }


@api_view(["GET", "POST", "DELETE"])
@validation_errors
def trip_share(request, pk):
    """GET — наявне посилання (або порожньо); POST — створити чи повернути наявне; DELETE — відкликати."""
    trip = get_object_or_404(
        access.trips(request.user).select_related("allocation__order__customer", "allocation__order__shipper",
                                                  "allocation__order__consignee"),
        pk=pk,
    )
    company = _sharer_company(request.user, trip)
    if company is None:
        raise PermissionDenied("Поділитися трекінгом може замовник, вантажовідправник чи вантажоодержувач рейсу.")
    link = ShareLink.objects.filter(trip=trip).first()
    if request.method == "GET":
        return Response(_state(trip, link, request.user))
    access.require(request.user, perm.TRIPS)
    if request.method == "DELETE":
        if link is not None:
            link.delete()
            log(request.user, "share_link_revoked", trip,
                f"Відкликано публічне посилання на трекінг рейсу {trip.ttn_number}.", company=company)
        return Response(_state(trip, None, request.user))
    if trip.status not in VISIBLE:
        raise PermissionDenied("Трекінгом можна поділитися від прибуття на завантаження до кінця розвантаження.")
    if link is None:
        link = share_link(trip)
        log(request.user, "share_link", trip, f"Створено публічне посилання на трекінг рейсу {trip.ttn_number}.",
            company=company)
    return Response(_state(trip, link, request.user))
