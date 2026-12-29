"""Сповіщення черги: компаніям — через notifications/events.py, водієві — через канал сповіщень водію.

Канал водію (push, звук) робить інший напрямок: функція notifications.driver.notify_driver. Поки її немає
(або вона впала), водій усе одно бачить слот, номер у черзі й виклик на своїй сторінці — у її даних
(api/driver_views.py → queue); тут лише запис у журнал сервера.
"""

import logging

from django.utils import timezone

from notifications import events as notify

from . import services
from .models import Visit

logger = logging.getLogger(__name__)

try:  # канал сповіщень водію (інша гілка); координатор прибере заглушку після злиття
    from notifications.driver import notify_driver
except ImportError:  # pragma: no cover — залежить від того, чи злито гілку каналу водію
    notify_driver = None


def tell_driver(trip, kind: str, text: str, *, sound: bool = False) -> None:
    if notify_driver is None:
        logger.info("Сповіщення водію (канал ще не підключено) %s, рейс %s: %s", kind, trip.pk, text)
        return
    try:
        notify_driver(trip, kind, text, url=None, sound=sound)
    except Exception:  # noqa: BLE001 — збій каналу водію не ламає дію в черзі
        logger.exception("Не вдалося сповістити водія (рейс %s, %s)", trip.pk, kind)


def slot_booked(visit: Visit, actor=None, moved: bool = False, by_point: bool = False) -> None:
    text = services.slot_text(visit)
    notify.queue_slot(visit, text, actor, moved=moved, by_point=by_point)
    side = visit.get_side_display().lower()
    tell_driver(visit.trip, "queue_slot",
                f"{'Слот перенесено' if moved else 'Ваш слот'} ({side}): {visit.point.name}, {text}")


def reminder(visit: Visit) -> None:
    text = services.slot_text(visit)
    notify.queue_reminder(visit, text)
    tell_driver(visit.trip, "queue_reminder", f"Нагадування: слот {text}, {visit.point.name}")


def late(visit: Visit) -> None:
    eta = visit.trip.eta_unloading_at
    notify.queue_late(visit, services.slot_text(visit), f"{timezone.localtime(eta):%d.%m %H:%M}" if eta else "—")


def called(visit: Visit, actor=None) -> None:
    notify.queue_called(visit, actor)
    note = f": {visit.call_note}" if visit.call_note else ""
    tell_driver(visit.trip, "queue_called", f"Заїжджайте{note} — {visit.point.name}", sound=True)


def no_show(visit: Visit) -> None:
    text = services.slot_text(visit)
    notify.queue_no_show(visit, text)
    tell_driver(visit.trip, "queue_no_show",
                f"Слот {text} згорів: ви не відмітилися на точці. Зверніться до диспетчера.")


def idle_started(visit: Visit) -> None:
    notify.queue_idle_started(visit)


def paused(point, paused_now: bool, reason: str = "", actor=None) -> None:
    visits = list(services.active_visits(point))
    notify.queue_paused(point, visits, paused_now, reason, actor)
    text = (f"{point.name}: приймання зупинено — {reason}" if paused_now else f"{point.name}: приймання відновлено")
    for v in visits:
        tell_driver(v.trip, "queue_paused", text)
