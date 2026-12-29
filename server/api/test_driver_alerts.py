"""Сповіщення водію (рішення 29.12.2026, хвиля 2): переадресація й зміна вікна завантаження через notify_driver
(звук — лише якщо змінюється маршрут чи час), виклик черги прочитано після «Заїжджаю»."""

import datetime

from django.urls import reverse
from django.utils import timezone

from fleet.models import DriverAccess
from notifications import events as notify
from notifications.models import DriverNotice
from queues import services as queue_services
from queues.models import Visit
from trips import services as trip_services
from trips.models import Trip

from .test_redirect import AGRO, PT, RedirectBase


class DriverRouteNoticeTests(RedirectBase):
    def test_driver_gets_notice_after_redirect_approved(self):
        trip = self.in_transit
        self.login(AGRO)
        self.assertEqual(self.redirect(trip).status_code, 201)
        self.assertFalse(DriverNotice.objects.filter(trip=trip, kind="route_changed").exists())  # ще не погоджено
        req = trip.change_requests.get(kind="redirect")
        self.login(PT)
        self.assertEqual(self.act(req, "approve").status_code, 200)
        n = DriverNotice.objects.get(trip=trip, kind="route_changed")
        self.assertEqual(n.driver_id, trip.driver_id)
        self.assertTrue(n.sound)
        self.assertIn(self.izmail.name, n.text)
        self.assertIn(str(self.dunai), n.text)  # новий одержувач
        # водій бачить його у своїх сповіщеннях
        token = DriverAccess.issue(trip.driver)
        unread = self.client.get(reverse("api:driver-notices", args=[token])).json()["unread"]
        self.assertIn(n.id, [x["id"] for x in unread])


class LoadingWindowNoticeTests(RedirectBase):
    def test_loading_delay_tells_driver_sound_only_when_time_changes(self):
        trip = self.planned
        shipper = trip.order.shipper
        ready = timezone.now() + datetime.timedelta(hours=3)
        for expected_sound in (True, False):  # той самий час удруге — без звуку
            report = trip_services.create_site_report(trip, "loading_delay", "shipper", shipper, "not_ready",
                                                      ready_at=ready)
            notify.site_report(report)
            n = DriverNotice.objects.filter(trip=trip, kind="loading_window").latest("id")
            self.assertEqual(n.sound, expected_sound)
            self.assertIn(f"{timezone.localtime(ready):%H:%M}", n.text)
        report = trip_services.create_site_report(trip, "loading_delay", "shipper", shipper, "not_ready",
                                                  ready_at=ready + datetime.timedelta(hours=1))
        notify.site_report(report)
        self.assertTrue(DriverNotice.objects.filter(trip=trip, kind="loading_window").latest("id").sound)


class QueueCallReadTests(RedirectBase):
    def test_enter_marks_call_notice_read(self):
        visit = Visit.objects.filter(state=Visit.State.CALLED).select_related("trip").first()
        self.assertIsNotNone(visit, "у демо є машина, яку викликали")
        trip = Trip.objects.get(pk=visit.trip_id)
        DriverNotice.objects.filter(trip=trip, kind="queue_called").delete()
        call = DriverNotice.objects.create(driver=trip.driver, trip=trip, kind="queue_called", text="Заїжджайте",
                                           sound=True)
        other = DriverNotice.objects.create(driver=trip.driver, trip=trip, kind="trip_assigned", text="Рейс")
        token = DriverAccess.issue(trip.driver)
        self.assertEqual(queue_services.visit_of(trip, visit.side).state, Visit.State.CALLED)
        r = self.client.post(reverse("api:driver-step", args=[token, trip.pk, "queue_enter"]), {},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        call.refresh_from_db()
        other.refresh_from_db()
        self.assertIsNotNone(call.read_at)
        self.assertIsNone(other.read_at)  # інші сповіщення — як були
