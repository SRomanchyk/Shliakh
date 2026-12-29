"""Тривога «немає GPS» (docs/exception-processes.md, 6.2): рейс «в дорозі», а нових точок немає довше за
TRACKING_NO_GPS_HOURS (за замовчуванням 3 год) → термінове сповіщення перевізнику й замовнику.

Один раз на кожне зникнення: повторно — лише коли з'явилися нові точки, а потім знову зникли. Окремого
поля «тривогу надіслано» немає: ознака — уже надіслане сповіщення про цей рейс після останньої точки.
Вид сповіщення — «Інцидент у рейсі» (INCIDENT), окремого не створюємо.

Запускає задача розкладу tracking.tasks.check_no_gps (кожні TRACKING_NO_GPS_CHECK_MINUTES хв).
"""

import datetime
import logging

from django.conf import settings
from django.db.models import Max
from django.utils import timezone

from notifications.models import Notification
from notifications.services import notify_companies
from trips.models import Trip

logger = logging.getLogger(__name__)

NO_GPS_PREFIX = "Немає GPS"


def _trip_link(trip) -> str:
    return f"/cabinet/trips/{trip.pk}"


def last_sign_of_life(trip):
    """Остання ознака, що машина на зв'язку: остання GPS-точка або виїзд із завантаження — що пізніше."""
    moments = [m for m in (getattr(trip, "last_position_at", None), trip.departed_loading_at) if m]
    return max(moments) if moments else None


def already_alerted(trip, since) -> bool:
    """Тривогу про це зникнення вже надіслано (сповіщення після останньої ознаки зв'язку)."""
    return Notification.objects.filter(
        kind=Notification.Kind.INCIDENT, link=_trip_link(trip), text__startswith=NO_GPS_PREFIX, created_at__gte=since,
    ).exists()


def check_no_gps(now=None, hours=None) -> list[Trip]:
    """Перевірити всі рейси «в дорозі» і надіслати тривоги. Повертає рейси, про які надіслано."""
    now = now or timezone.now()
    hours = hours if hours is not None else int(getattr(settings, "TRACKING_NO_GPS_HOURS", 3))
    limit = now - datetime.timedelta(hours=hours)
    trips = (Trip.objects.filter(status=Trip.Status.IN_TRANSIT)
             .annotate(last_position_at=Max("positions__at"))
             .select_related("allocation__carrier", "allocation__order__customer", "tractor"))
    alerted = []
    for trip in trips:
        since = last_sign_of_life(trip)
        if since is None or since > limit or already_alerted(trip, since):
            continue
        silent = now - since
        silent_h = int(silent.total_seconds() // 3600)
        text = (f"{NO_GPS_PREFIX} понад {silent_h} год у рейсі ТТН {trip.ttn_number} (машина {trip.tractor.plate}). "
                f"Остання точка: {timezone.localtime(since):%d.%m %H:%M}. Зв'яжіться з водієм.")
        sent = notify_companies([trip.allocation.carrier, trip.order.customer], Notification.Kind.INCIDENT,
                                text, _trip_link(trip), urgent=True)
        if not sent:
            logger.warning("Тривога «немає GPS» для рейсу %s: немає кому надіслати (немає активних працівників).",
                           trip.ttn_number)
        alerted.append(trip)
    return alerted
