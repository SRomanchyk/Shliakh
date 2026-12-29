"""Сповіщення водію (рішення Сергія 29.12.2026): банер і звук на сторінці водія + push на телефон.

notify_driver() — єдина точка входу для всіх модулів (призначення рейсу, скасування, заміна екіпажу, виклик
«заїжджайте» з електронної черги…). Сповіщення завжди зберігається (водій побачить його на сторінці), а push
іде на всі діючі підписки водія після успішного завершення транзакції — фоновою задачею (config.celery.enqueue).
Без Redis задача виконується одразу; збій push-сервісу лише записується в журнал і дію не ламає.

SMS — пізніше, коли буде шлюз; застосунок Flutter — пізніше (сповіщення з цієї моделі він теж зможе брати).
"""

import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import DriverNotice, DriverPushSubscription

logger = logging.getLogger(__name__)

DRIVER_HOME = "/d/"  # сторінка /d/ сама відкриває особисте посилання водія, збережене на телефоні


def _safe_url(url: str | None) -> str:
    """Лише адреси в межах сторінок водія: push не має вести на чужий сайт."""
    url = (url or "").strip()
    if url.startswith("/d/") and "//" not in url[1:] and len(url) <= 200:
        return url
    return ""


def active_access(driver):
    """Діючий вхід водія (посилання чи SMS) або None."""
    from fleet.models import DriverAccess  # автопарк не залежить від сповіщень

    return (DriverAccess.objects.filter(driver=driver, is_active=True, driver__is_active=True)
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())).first())


def live_subscriptions(access):
    return DriverPushSubscription.objects.filter(access=access, access_hash=access.token_hash, is_active=True)


def notify_driver(trip, kind: str, text: str, *, url: str | None = None, sound: bool = False) -> None:
    """Сповістити водія рейсу. Немає водія — нічого; немає діючого входу — лише зберегти."""
    driver = getattr(trip, "driver", None) if trip is not None else None
    if driver is None:
        return
    send_to_driver(driver, trip, kind, text, url=url, sound=sound)


def send_to_driver(driver, trip, kind: str, text: str, *, url: str | None = None,
                   sound: bool = False) -> DriverNotice:
    """Те саме для конкретного водія (наприклад, попереднього водія рейсу після заміни)."""
    notice = DriverNotice.objects.create(
        driver=driver, trip=trip, kind=str(kind)[:30], text=" ".join(str(text).split())[:300],
        url=_safe_url(url), sound=bool(sound),
    )
    access = active_access(driver)
    if access is not None and live_subscriptions(access).exists():
        transaction.on_commit(lambda: _enqueue(notice.pk))
    return notice


def _enqueue(notice_id: int) -> None:
    from config.celery import enqueue

    from .tasks import send_driver_push

    try:
        enqueue(send_driver_push, notice_id)
    except Exception:  # noqa: BLE001 — сповіщення збережено; push — не критично
        logger.exception("Не вдалося надіслати push водію (сповіщення %s)", notice_id)


def push_notice(notice_id: int) -> int:
    """Надіслати push про сповіщення на всі діючі підписки водія. Повертає, на скільки пристроїв дійшло."""
    from . import webpush

    notice = DriverNotice.objects.select_related("trip").filter(pk=notice_id).first()
    if notice is None or notice.read_at is not None:
        return 0
    access = active_access(notice.driver_id)
    if access is None:
        return 0
    subs = list(live_subscriptions(access))
    if not subs:
        return 0
    vapid = webpush.vapid_keys()
    payload = {
        "title": "Шлях · водій", "body": notice.text, "url": notice.url or DRIVER_HOME,
        "tag": f"shliakh-{notice.trip_id or 0}-{notice.kind}", "sound": notice.sound, "id": notice.pk,
    }
    delivered = 0
    for sub in subs:
        try:
            result = webpush.send(sub.endpoint, sub.p256dh, sub.auth, payload, vapid=vapid,
                                  urgency="high" if notice.sound else "normal")
        except Exception:  # noqa: BLE001 — зіпсовані ключі підписки тощо: вимикаємо лише її
            logger.exception("Push водію: помилка підготовки повідомлення (підписка %s)", sub.pk)
            _disable(sub, "некоректні ключі підписки")
            continue
        if result.ok:
            delivered += 1
            DriverPushSubscription.objects.filter(pk=sub.pk).update(failures=0, last_success_at=timezone.now())
        elif result.gone:
            _disable(sub, f"push-сервіс: підписки немає ({result.status or 'адреса не дозволена'})")
        else:
            sub.failures += 1
            logger.warning("Push водію не доставлено: код %s (підписка %s, збій %s поспіль)",
                           result.status, sub.pk, sub.failures)
            if sub.failures >= 10:
                _disable(sub, f"10 збоїв поспіль (останній код {result.status})")
            else:
                DriverPushSubscription.objects.filter(pk=sub.pk).update(failures=sub.failures)
    if delivered:
        DriverNotice.objects.filter(pk=notice.pk).update(pushed=delivered)
    return delivered


def _disable(sub, reason: str) -> None:
    DriverPushSubscription.objects.filter(pk=sub.pk).update(is_active=False, disabled_reason=reason[:100])


def disable_old_logins(access) -> int:
    """Новий вхід водія (новий відбиток посилання): підписки попереднього телефона більше не діють."""
    return (DriverPushSubscription.objects.filter(access=access, is_active=True)
            .exclude(access_hash=access.token_hash)
            .update(is_active=False, disabled_reason="новий вхід водія на іншому телефоні"))


# --- Події рейсу → водію (викликаються з notifications/events.py і api/actions.py) -----------------

def _route(trip) -> str:
    o = trip.order
    return f"{o.loading_point.name} → {o.unloading_point.name}"


def trip_assigned(trip) -> None:
    trailer = f" + {trip.trailer.plate}" if trip.trailer_id else ""
    notify_driver(trip, "trip_assigned",
                  f"Новий рейс ТТН {trip.ttn_number} на {trip.date:%d.%m.%Y}: {_route(trip)}, "
                  f"{trip.order.cargo_name}, {trip.tractor.plate}{trailer}.")


def trip_cancelled(trip, reason: str = "") -> None:
    why = f": {reason}" if reason else ""
    notify_driver(trip, "trip_cancelled",
                  f"Рейс ТТН {trip.ttn_number} ({trip.date:%d.%m.%Y}, {_route(trip)}) скасовано{why}. "
                  "Не їдьте на завантаження; питання — до диспетчера.", sound=True)


def crew_changed(req) -> None:
    """Заміна водія чи машини в рейсі: новому водію — рейс, попередньому — що його знято."""
    trip = req.trip
    trailer = f", причіп {trip.trailer.plate}" if trip.trailer_id else ""
    old, new = req.old_driver, trip.driver
    if old is not None and new is not None and old.pk != new.pk:
        send_to_driver(old, trip, "trip_removed",
                       f"Вас знято з рейсу ТТН {trip.ttn_number} ({_route(trip)}): {req.reason}. "
                       "Подробиці — у диспетчера.", sound=True)
        notify_driver(trip, "crew_changed",
                      f"Вас призначено на рейс ТТН {trip.ttn_number} ({trip.date:%d.%m.%Y}, {_route(trip)}): "
                      f"тягач {trip.tractor.plate}{trailer}. Причина заміни: {req.reason}.", sound=True)
    else:
        notify_driver(trip, "crew_changed",
                      f"У рейсі ТТН {trip.ttn_number} змінено машину: тягач {trip.tractor.plate}{trailer}. "
                      f"Причина: {req.reason}.", sound=True)


def loading_delayed(report) -> None:
    """Відправник зафіксував затримку відвантаження: вантаж буде готовий пізніше — фактично нове вікно завантаження
    (рішення 29.12.2026, хвиля 2). Звук — лише якщо час справді змінився (повторне повідомлення з тим самим часом —
    без звуку)."""
    trip = report.trip
    if report.ready_at is None:
        return
    before = (trip.site_reports.filter(kind=report.kind, ready_at__isnull=False).exclude(pk=report.pk)
              .order_by("-created_at").values_list("ready_at", flat=True).first())
    ready = timezone.localtime(report.ready_at)
    notify_driver(trip, "loading_window",
                  f"Завантаження зсунуто (ТТН {trip.ttn_number}, {trip.cur_loading_point.name}): вантаж буде готовий "
                  f"{ready:%d.%m о %H:%M} — {report.get_reason_display().lower()}. Простій з цього часу — з вини "
                  "відправника; питання — до диспетчера.", sound=before != report.ready_at)


def incident_cleared(trip) -> None:
    notify_driver(trip, "incident_cleared",
                  f"Інцидент у рейсі ТТН {trip.ttn_number} знято диспетчером: рейс продовжується.")
