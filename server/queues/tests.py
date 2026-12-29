"""Електронна черга й слоти (хвиля 2): слоти, бронювання, черга, виклик, «не з'явився», простій від слоту,
екран складу, Excel, сторінка водія. Дані — демо (load_demo_trips), годинник — «зараз» демо (20.12.2026 13:20)."""

import datetime
import io
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from fleet.models import DriverAccess
from notifications.models import Notification
from points.models import Point
from trips import services as trip_services
from trips.demo_clock import clock
from trips.models import Trip, TripEvent

from . import services as q
from .models import PointQueueSettings, Visit

S, V, SIDE = Trip.Status, Visit.State, Visit.Side
NYVA = "agronom@nyva.example"            # відправник, тік «Нива Полтавщини» (слоти, без обов'язкового запису)
TERMINAL = "terminal@chzt.example"       # одержувач, порт Чорноморськ (слоти, запис обов'язковий)
ZL = "dispatch@zernolog.example"         # перевізник
AGRO = "logist@agro-shid.example"        # замовник
M = datetime.timedelta(minutes=1)


class QueueBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.now = clock(None).now
        cls.nyva = Point.objects.get(name__startswith="Тік ПСП")
        cls.terminal = Point.objects.get(name__startswith="Зерновий термінал")

    def setUp(self):
        patcher = mock.patch("django.utils.timezone.now", return_value=self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def planned(self):
        return Trip.objects.filter(allocation__order__number=1042, status=S.PLANNED).order_by("date", "seq")

    def trip(self, status):
        return Trip.objects.filter(allocation__order__number=1042, status=status).order_by("seq").first()


class SlotTests(QueueBase):
    def test_windows_follow_schedule(self):
        day = datetime.date(2026, 12, 21)
        self.assertEqual(len(q.windows(self.nyva, SIDE.LOADING, day)), 15)  # 06:00–21:00 щодня
        p = Point(schedule={}, use=Point.Use.BOTH)
        self.assertEqual(len(q.windows(p, SIDE.LOADING, day)), 24)  # графік не задано — цілодобово
        p.schedule = {"mon": [["08:00", "12:30"]]}
        self.assertEqual([(a.hour, a.minute, b.hour, b.minute) for a, b in q.windows(p, SIDE.LOADING, day)][-1],
                         (12, 0, 12, 30))
        self.assertEqual(q.windows(p, SIDE.LOADING, datetime.date(2026, 12, 22)), [])  # вівторок — вихідний

    def test_demo_has_queue(self):
        for t in self.planned():
            v = q.visit_of(t, SIDE.LOADING)
            self.assertIsNotNone(v, t)
            self.assertEqual(v.state, V.BOOKED)
            self.assertEqual(v.slot_start.date(), t.date)
        loading = q.visit_of(self.trip(S.LOADING), SIDE.LOADING)
        self.assertEqual(loading.state, V.CALLED)
        self.assertTrue(loading.unbooked)
        unloading = q.visit_of(self.trip(S.UNLOADING), SIDE.UNLOADING)
        self.assertEqual(unloading.state, V.WAITING)
        in_transit = [q.visit_of(t, SIDE.UNLOADING) for t in Trip.objects.filter(status=S.IN_TRANSIT)]
        self.assertTrue(all(v and v.state == V.BOOKED for v in in_transit))
        self.assertEqual(sorted(v.slot_confirmed for v in in_transit), [False, True])

    def test_capacity_and_reschedule(self):
        PointQueueSettings.objects.filter(point=self.nyva, side=SIDE.LOADING).update(throughput_per_hour=1)
        planned = list(self.planned())
        t1, t2 = next((a, b) for a, b in zip(planned, planned[1:]) if a.date == b.date)  # два рейси на день
        v2 = q.visit_of(t2, SIDE.LOADING)
        taken = q.visit_of(t1, SIDE.LOADING).slot_start
        with self.assertRaisesMessage(Exception, "уже зайнятий"):
            q.book(t2, SIDE.LOADING, taken)
        # точка переносить слот менш ніж за 12 год — первинний слот запам'ятовується
        at = v2.slot_start - 2 * M * 60
        free = next(s for s in q.free_slots(t2.order.loading_point, SIDE.LOADING, t2.date, exclude=v2, now=at)
                    if s["free"] and s["start"] > at and s["start"] != v2.slot_start)
        visit, moved = q.book(t2, SIDE.LOADING, free["start"], by_point=True, now=at)
        self.assertTrue(moved)
        self.assertEqual(visit.original_slot_start, v2.slot_start)

    def test_loading_slot_only_on_trip_date(self):
        t = self.planned().first()
        other = datetime.datetime.combine(t.date + datetime.timedelta(days=1), datetime.time(10),
                                          tzinfo=timezone.get_current_timezone())
        with self.assertRaisesMessage(Exception, "лише на дату рейсу"):
            q.book(t, SIDE.LOADING, other)


class CreateTripTests(QueueBase):
    def test_required_slot_on_assign(self):
        PointQueueSettings.objects.filter(point=self.nyva, side=SIDE.LOADING).update(queue_required=True)
        t = self.planned().filter(allocation__carrier__code="99000109").last()
        Trip.objects.filter(pk=t.pk).update(status=S.CANCELLED)  # звільнити рейс за договором
        self.login(ZL)
        data = {"allocation": t.allocation_id, "tractor": t.tractor_id, "date": t.date.isoformat()}
        r = self.client.post(reverse("api:trip-create"), data, content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("обов'язковий", r.json()["detail"])
        slots = self.client.get(reverse("api:queue-point-slots", args=[self.nyva.pk]), {"date": t.date}).json()
        free = next(s for s in slots["slots"] if s["free"])
        r = self.client.post(reverse("api:trip-create"), {**data, "slot": free["start"]},
                             content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        visit = Visit.objects.get(trip_id=r.json()["id"], side=SIDE.LOADING)
        self.assertEqual(visit.state, V.BOOKED)
        self.assertTrue(Notification.objects.filter(company__code="99000102", text__contains="Заброньовано слот")
                        .exists())


class ArrivalAndIdleTests(QueueBase):
    def test_early_arrival_queues_from_slot_and_idle_from_slot(self):
        t = self.planned().first()
        v = q.visit_of(t, SIDE.LOADING)
        Trip.objects.filter(pk=t.pk).update(date=self.now.date())
        t.refresh_from_db()
        trip_services.arrive_loading(t, at=v.slot_start - 40 * M)
        v.refresh_from_db()
        self.assertEqual(v.state, V.WAITING)
        self.assertEqual(v.queued_at, v.slot_start)
        trip_services.load(t, Decimal("25"), at=v.slot_start + 4 * 60 * M)
        idle = trip_services.idle_time(t)["loading"]
        self.assertEqual(idle["idle_from"], v.slot_start)
        self.assertEqual(idle["stay_min"], 240)  # від слоту, а не від прибуття (280 хв)
        self.assertEqual(idle["over_hours"], Decimal(1))

    def test_late_arrival_burns_slot_idle_from_call(self):
        t = self.planned().first()
        v = q.visit_of(t, SIDE.LOADING)
        trip_services.arrive_loading(t, at=v.slot_end + 31 * M)
        v.refresh_from_db()
        self.assertTrue(v.late)
        q.call(v, "ваги 2", now=v.slot_end + 90 * M)
        trip_services.load(t, Decimal("25"), at=v.slot_end + 6 * 60 * M)
        idle = trip_services.idle_time(t)["loading"]
        self.assertEqual(idle["idle_from"], v.slot_end + 90 * M)

    def test_point_without_slots_idle_unchanged(self):
        t = self.trip(S.UNLOADING)  # порт: прибула в межах запропонованого слоту
        v = q.visit_of(t, SIDE.UNLOADING)
        self.assertIsNotNone(v.slot_start)
        self.assertEqual(q.idle_start(v), t.arrived_unloading_at)

    def test_far_from_point_flag_and_notification(self):
        t = self.planned().first()
        token = DriverAccess.issue(t.driver, None)
        Trip.objects.filter(pk=t.pk).update(date=self.now.date())
        r = self.client.post(reverse("api:driver-step", args=[token, t.pk, "arrive_loading"]),
                             {"lat": "49.700000", "lng": "34.371200"}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        v = q.visit_of(t, SIDE.LOADING)
        self.assertTrue(v.far)
        self.assertGreater(v.distance_m, 6000)
        self.assertEqual(r.json()["queue"]["state"], V.WAITING)
        self.assertIsNotNone(r.json()["queue"]["number"])
        text = Notification.objects.filter(company__code="99000102").latest("id").text
        self.assertIn("далеко від точки", text)
        self.assertIn("У черзі №", text)


class SiteQueueTests(QueueBase):
    def test_call_skip_serve(self):
        t = self.trip(S.UNLOADING)
        v = q.visit_of(t, SIDE.UNLOADING)
        self.login(TERMINAL)
        r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "call"]), {"note": "ваги 2"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(Notification.objects.filter(company=t.allocation.carrier, text__contains="ваги 2").exists())
        r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "skip"]))
        self.assertEqual(r.status_code, 400)  # 15 хв ще не минуло
        with mock.patch("django.utils.timezone.now", return_value=self.now + 16 * M):
            r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "skip"]))
        self.assertEqual(r.status_code, 200, r.content)
        v.refresh_from_db()
        self.assertEqual((v.state, v.skipped), (V.WAITING, 1))
        r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "serve"]))
        self.assertEqual(r.json()["state"], V.SERVING)
        self.assertTrue(TripEvent.objects.filter(trip=t, note__startswith="Черга: викликано").exists())

    def test_carrier_cannot_call(self):
        v = q.visit_of(self.trip(S.UNLOADING), SIDE.UNLOADING)
        self.login(get_user_model().objects.filter(memberships__company=v.trip.allocation.carrier).first().email)
        r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "call"]))
        self.assertEqual(r.status_code, 404)

    def test_pause_blocks_call(self):
        v = q.visit_of(self.trip(S.UNLOADING), SIDE.UNLOADING)
        self.login(TERMINAL)
        r = self.client.post(reverse("api:queue-point-action", args=[self.terminal.pk, "pause"]),
                             {"reason": "ремонт ваг"}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(PointQueueSettings.objects.get(point=self.terminal, side=SIDE.UNLOADING).is_paused)
        r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "call"]))
        self.assertEqual(r.status_code, 400)
        self.client.post(reverse("api:queue-point-action", args=[self.terminal.pk, "resume"]))
        r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "call"]))
        self.assertEqual(r.status_code, 200)

    def test_consignee_screen_only_loaded(self):
        self.login(TERMINAL)
        data = self.client.get(reverse("api:queue-point", args=[self.terminal.pk])).json()
        coming = data["tabs"]["coming"]
        self.assertTrue(coming)
        self.assertTrue(all(r["status"] == S.IN_TRANSIT for r in coming))
        self.assertEqual([r["ttn_number"] for r in data["tabs"]["queue"]], [self.trip(S.UNLOADING).ttn_number])
        self.assertEqual(data["tabs"]["queue"][0]["number"], 1)
        self.assertIn(self.terminal.pk, [p["id"] for p in self.client.get(reverse("api:queue-points")).json()])

    def test_shipper_screen_and_excel(self):
        self.login(NYVA)
        day = self.planned().first().date
        data = self.client.get(reverse("api:queue-point", args=[self.nyva.pk]), {"date": day}).json()
        self.assertTrue(data["tabs"]["coming"])
        self.assertTrue(all(r["side"] == SIDE.LOADING for r in data["tabs"]["coming"]))
        self.assertEqual(len(data["tabs"]["queue"]), 1)  # машина, що зараз на тіку (викликана)
        r = self.client.get(reverse("api:report", args=["queue"]), {"point": self.nyva.pk, "tab": "coming",
                                                                   "date": day})
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        # чужа точка — ні
        r = self.client.get(reverse("api:queue-point", args=[self.terminal.pk]))
        self.assertEqual(r.status_code, 404)


class TripQueueTests(QueueBase):
    def test_carrier_confirms_unloading_slot(self):
        t = next(t for t in Trip.objects.filter(status=S.IN_TRANSIT)
                 if not q.visit_of(t, SIDE.UNLOADING).slot_confirmed)
        self.login(get_user_model().objects.filter(memberships__company=t.allocation.carrier).first().email)
        data = self.client.get(reverse("api:trip-queue", args=[t.pk])).json()
        entry = data["sides"]["unloading"]
        self.assertEqual(entry["can_book"], "carrier")
        self.assertFalse(entry["visit"]["slot_confirmed"])
        start = entry["visit"]["slot_start"]
        r = self.client.post(reverse("api:trip-queue-book", args=[t.pk]),
                             {"side": "unloading", "start": start.isoformat() if hasattr(start, "isoformat") else start},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(q.visit_of(t, SIDE.UNLOADING).slot_confirmed)

    def test_customer_sees_queue_position(self):
        t = self.trip(S.UNLOADING)
        self.login(AGRO)
        data = self.client.get(reverse("api:trip-queue", args=[t.pk])).json()
        visit = data["sides"]["unloading"]["visit"]
        self.assertEqual(visit["number"], 1)
        self.assertIsNone(data["sides"]["unloading"]["can_book"])

    def test_consignee_sees_only_unloading(self):
        self.login(TERMINAL)
        data = self.client.get(reverse("api:trip-queue", args=[self.trip(S.UNLOADING).pk])).json()
        self.assertEqual(list(data["sides"]), ["unloading"])


class TimerTests(QueueBase):
    def test_no_show_and_reminder(self):
        t = self.planned().first()
        v = q.visit_of(t, SIDE.LOADING)
        r = q.run_timers(now=v.slot_start - 90 * M)
        self.assertGreaterEqual(r["reminders"], 1)
        self.assertEqual(q.run_timers(now=v.slot_start - 80 * M)["reminders"], 0)  # лише раз
        r = q.run_timers(now=v.slot_end + 31 * M)
        self.assertGreaterEqual(r["no_show"], 1)
        v.refresh_from_db()
        self.assertEqual(v.state, V.NO_SHOW)
        self.assertTrue(Notification.objects.filter(company=t.allocation.carrier, text__contains="Не з'явився")
                        .exists())
        # нове бронювання після «не з'явився» — той самий запис знову заброньовано
        free = next(s for s in q.free_slots(self.nyva, SIDE.LOADING, t.date, now=v.slot_end + 31 * M) if s["free"])
        visit, _ = q.book(t, SIDE.LOADING, free["start"], now=v.slot_end + 31 * M)
        self.assertEqual((visit.pk, visit.state), (v.pk, V.BOOKED))

    def test_idle_started_once(self):
        v = q.visit_of(self.trip(S.UNLOADING), SIDE.UNLOADING)
        q.run_timers(now=v.arrived_at + 2 * 60 * M)
        v.refresh_from_db()
        self.assertIsNone(v.idle_notified_at)  # безкоштовні 3 год ще не минули
        at = v.arrived_at + 3 * 60 * M + M
        q.run_timers(now=at)
        v.refresh_from_db()
        self.assertEqual(v.idle_notified_at, at)
        q.run_timers(now=at + 60 * M)
        v.refresh_from_db()
        self.assertEqual(v.idle_notified_at, at)  # лише раз
        self.assertTrue(Notification.objects.filter(company__code="99000105", text__contains="Почався простій")
                        .exists())

    def test_command(self):
        out = io.StringIO()
        call_command("queue_timers", stdout=out)
        self.assertIn("Не з'явилися", out.getvalue())

    def test_cancelled_trip_frees_slot(self):
        t = self.planned().first()
        t.status = S.CANCELLED
        t.save(update_fields=["status"])
        self.assertIsNone(q.visit_of(t, SIDE.LOADING))
        self.assertEqual(Visit.objects.get(trip=t).state, V.CANCELLED)


class DriverQueueTests(QueueBase):
    def test_driver_sees_call_and_enters(self):
        t = self.trip(S.LOADING)
        token = DriverAccess.issue(t.driver, None)
        home = self.client.get(reverse("api:driver-home", args=[token])).json()
        current = next(x for x in home["trips"] if x["id"] == t.pk)
        self.assertEqual(current["queue"]["state"], V.CALLED)
        self.assertIn("ваги 1", current["queue"]["call_note"])
        r = self.client.post(reverse("api:driver-step", args=[token, t.pk, "queue_enter"]), {},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["queue"]["state"], V.SERVING)


# --- Два потоки черги (рішення 29.12.2026) -----------------------------------------------------------------

KHP = "zmina@prydniprovskyi-khp.example"  # власник Придніпровського КХП: приймання — слоти, відвантаження — жива


class TwoFlowsTests(QueueBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.khp = Point.objects.get(name__startswith="Придніпровський КХП")

    def fresh(self, point):
        return Point.objects.get(pk=point.pk)

    def test_demo_flows_differ(self):
        flows = q.flows_of(self.khp)
        self.assertEqual((flows[SIDE.UNLOADING].queue_mode, flows[SIDE.UNLOADING].queue_required,
                          flows[SIDE.UNLOADING].throughput_per_hour), ("slots", True, 6))
        self.assertEqual((flows[SIDE.LOADING].queue_mode, flows[SIDE.LOADING].throughput_per_hour), ("live", 3))
        monday, sunday = datetime.date(2026, 12, 21), datetime.date(2026, 12, 27)
        self.assertEqual(len(q.windows(self.khp, SIDE.UNLOADING, monday)), 15)  # графік точки 07:00–22:00
        self.assertEqual(len(q.windows(self.khp, SIDE.LOADING, monday)), 10)    # свій графік 08:00–18:00
        self.assertEqual(q.windows(self.khp, SIDE.LOADING, sunday), [])
        self.assertEqual(q.enabled_sides(self.terminal), [SIDE.UNLOADING])  # порт лише приймає

    def test_slot_capacity_per_flow(self):
        PointQueueSettings.objects.filter(point=self.khp).update(queue_mode="slots", throughput_per_hour=1,
                                                                 schedule={})
        khp = self.fresh(self.khp)
        day = datetime.date(2026, 12, 22)
        start = datetime.datetime.combine(day, datetime.time(10), tzinfo=timezone.get_current_timezone())
        trip = self.planned().first()  # ще без запису на вивантаження
        Visit.objects.create(trip=trip, side=SIDE.UNLOADING, point=khp, state=V.BOOKED, slot_start=start,
                             slot_end=start + 60 * M)
        at10 = {s["start"]: s for s in q.free_slots(khp, SIDE.UNLOADING, day)}[start]
        self.assertEqual(at10["free"], 0)
        at10 = {s["start"]: s for s in q.free_slots(khp, SIDE.LOADING, day)}[start]
        self.assertEqual(at10["free"], 1)  # відвантаження має свою місткість

    def test_pause_one_flow_as_owner(self):
        self.login(KHP)
        url = reverse("api:queue-point-action", args=[self.khp.pk, "pause"])
        r = self.client.post(url, {"reason": "ремонт ваг"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # два потоки — треба вказати, який
        r = self.client.post(url, {"reason": "ремонт ваг", "side": "loading"}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        flows = r.json()["flows"]
        self.assertTrue(flows["loading"]["paused"])
        self.assertFalse(flows["unloading"]["paused"])
        self.assertEqual(r.json()["sides"], ["unloading", "loading"])
        r = self.client.post(reverse("api:queue-point-action", args=[self.khp.pk, "settings"]),
                             {"side": "unloading", "late_tolerance_min": 60}, content_type="application/json")
        self.assertEqual(r.json()["flows"]["unloading"]["late_tolerance_min"], 60)
        self.assertEqual(q.flow(self.fresh(self.khp), SIDE.LOADING).late_tolerance_min, 30)

    def test_terminal_single_flow_needs_no_side(self):
        self.login(TERMINAL)
        r = self.client.post(reverse("api:queue-point-action", args=[self.terminal.pk, "pause"]),
                             {"reason": "ремонт", "side": "loading"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # у порту немає відвантаження

    def test_edit_flows_in_point_card(self):
        self.login(KHP)
        flows = {"unloading": {"queue_mode": "slots", "queue_required": True, "throughput_per_hour": "8"},
                 "loading": {"queue_mode": "live", "queue_required": True, "throughput_per_hour": "2",
                             "schedule": {"mon": [["09:00", "17:00"]]}}}
        r = self.client.post(reverse("api:point-update", args=[self.khp.pk]), {"flows": flows},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()["flows"]
        self.assertEqual(data["unloading"]["throughput_per_hour"], 8)
        self.assertFalse(data["loading"]["queue_required"])  # обов'язковий лише запис на час
        self.assertEqual(data["loading"]["hours"], "Пн 09:00–17:00; Вт–Нд — вихідний")
        self.assertTrue(data["loading"]["own_schedule"])
        bad = self.client.post(reverse("api:point-update", args=[self.khp.pk]),
                               {"flows": {"loading": {"throughput_per_hour": "0"}}}, content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("flows.loading.throughput_per_hour", bad.json()["errors"])
        # чужий склад змінювати не можна
        self.login(TERMINAL)
        r = self.client.post(reverse("api:point-update", args=[self.khp.pk]), {"flows": flows},
                             content_type="application/json")
        self.assertIn(r.status_code, (403, 404))

    def test_queue_screen_shows_both_flows(self):
        self.login(KHP)
        points = {p["id"]: p for p in self.client.get(reverse("api:queue-points")).json()}
        self.assertEqual(set(points[self.khp.pk]["flows"]), {"loading", "unloading"})
        data = self.client.get(reverse("api:queue-point", args=[self.khp.pk])).json()
        self.assertEqual(data["point"]["flows"]["loading"]["title"], "Відвантаження")
        self.assertEqual(data["point"]["flows"]["unloading"]["mode"], "slots")
        r = self.client.get(reverse("api:report", args=["queue"]), {"point": self.khp.pk, "side": "loading"})
        self.assertEqual(r.status_code, 200)


class OwnerVisibilityTests(QueueBase):
    """Власник складу бачить усі машини на своїй точці, навіть якщо одержувач у замовленні — інша компанія."""

    def setUp(self):
        super().setUp()
        from companies.models import Company
        from orders.models import Order

        self.mill = Company.objects.get(code="99000106")  # інший одержувач (зерно зберігається на чужому складі)
        Order.objects.filter(number=1042).update(consignee=self.mill)

    def test_owner_sees_and_calls(self):
        t = self.trip(S.UNLOADING)
        v = q.visit_of(t, SIDE.UNLOADING)
        self.login(TERMINAL)  # власник терміналу, але вже не одержувач у замовленні
        data = self.client.get(reverse("api:queue-point", args=[self.terminal.pk])).json()
        self.assertTrue(data["point"]["is_owner"])
        self.assertEqual([r["ttn_number"] for r in data["tabs"]["queue"]], [t.ttn_number])
        self.assertTrue(data["tabs"]["coming"])
        row = data["tabs"]["queue"][0]
        self.assertFalse([k for k in row if "phone" in k or "rate" in k or "price" in k or "freight" in k])
        r = self.client.post(reverse("api:queue-visit-action", args=[v.pk, "call"]), {"note": "ваги 1"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_not_owner_not_consignee_sees_nothing(self):
        self.login(NYVA)
        r = self.client.get(reverse("api:queue-point", args=[self.terminal.pk]))
        self.assertEqual(r.status_code, 404)


class UnbookedIdleTests(QueueBase):
    def test_unbooked_at_required_point_idle_from_call(self):
        t = next(t for t in Trip.objects.filter(status=S.IN_TRANSIT, allocation__order__number=1042))
        Visit.objects.filter(trip=t, side=SIDE.UNLOADING).update(state=V.CANCELLED)  # слот не бронювали
        arrived = self.now - 4 * 60 * M
        trip_services.arrive_unloading(t, at=arrived)
        v = q.visit_of(t, SIDE.UNLOADING)
        self.assertTrue(v.unbooked and v.idle_from_call)
        self.assertEqual(v.state, V.WAITING)  # жива черга
        self.assertEqual(q.idle_start(v, self.now), self.now)  # до виклику простій не йде
        q.call(v, "ваги 2", now=arrived + 3 * 60 * M)
        t.refresh_from_db()
        trip_services.deliver(t, t.loaded_t, at=arrived + 7 * 60 * M)
        idle = trip_services.idle_time(t)["unloading"]
        self.assertEqual(idle["idle_from"], arrived + 3 * 60 * M)  # від виклику, а не від прибуття
        self.assertEqual(idle["stay_min"], 240)

    def test_unbooked_at_optional_point_idle_from_arrival(self):
        v = q.visit_of(self.trip(S.LOADING), SIDE.LOADING)  # тік: слоти, запис не обов'язковий
        self.assertTrue(v.unbooked)
        self.assertFalse(v.idle_from_call)
        self.assertIsNone(q.idle_start(v))
