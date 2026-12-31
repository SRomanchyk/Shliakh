"""Запити на зміну рейсу (ПС-21, ПС-22, ПС-19): заміна машини чи водія, скасування замовником,
погодження, строки, сповіщення, права посад, сторінка водія, бейдж у списку рейсів."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from companies.models import Membership
from fleet.models import Driver, DriverAccess, DriverAssignment, Tractor, Trailer, TrailerCoupling
from notifications.models import Notification
from trips import change_services as changes
from trips.models import Trip, TripChangeRequest, TripEvent
from trips.tasks_changes import expire_change_requests

User = get_user_model()
P = Membership.Position
R = TripChangeRequest
S = Trip.Status

AGRO = "logist@agro-shid.example"        # замовник 1042 (логіст)
ZL = "dispatch@zernolog.example"         # перевізник рейсів 1042/09–12 (диспетчер)
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/06–08 (диспетчер, єдиний працівник)
NYVA = "agronom@nyva.example"            # відправник 1042
TERMINAL = "terminal@chzt.example"       # одержувач 1042


class ChangeBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.today = timezone.localdate()
        cls.planned = Trip.objects.get(allocation__order__number=1042, seq=10)      # ZL, тягач AE7121KT, завтра
        cls.loading = Trip.objects.get(allocation__order__number=1042, seq=9)      # ZL, на завантаженні
        cls.in_transit = Trip.objects.get(allocation__order__number=1042, seq=7)   # PT, у дорозі, ТТН зафіксована
        cls.agro = Membership.objects.get(user__email=AGRO).company
        cls.zl = Membership.objects.get(user__email=ZL).company
        cls.pt = Membership.objects.get(user__email=PT).company
        cls.zl1 = Tractor.objects.get(plate="AE7120KT")  # водій Савчук, зерновоз AE 2201 XT

    @staticmethod
    def colleague(email, company, position):
        user = User.objects.create_user(email=email, password="x", first_name="Колега", last_name=position)
        Membership.objects.create(user=user, company=company, position=position)
        return user

    def login(self, who):
        self.client.force_login(who if isinstance(who, User) else User.objects.get(email=who))

    def state(self, trip):
        return self.client.get(reverse("api:trip-changes", args=[trip.id]))

    def crew(self, trip, tractor, reason="Тягач не завівся", **extra):
        return self.client.post(reverse("api:trip-changes", args=[trip.id]),
                                {"kind": "crew", "tractor": tractor.id, "reason": reason, **extra},
                                content_type="application/json")

    def cancel(self, trip, reason="Покупець переніс приймання"):
        return self.client.post(reverse("api:trip-changes", args=[trip.id]), {"kind": "cancel", "reason": reason},
                                content_type="application/json")

    def act(self, req, action, note=""):
        return self.client.post(reverse("api:trip-change-action", args=[req.id, action]), {"note": note},
                                content_type="application/json")

    def tent_crew(self):
        """У Зерно-Логістика з'являється тягач із тентом і своїм водієм (інший тип кузова, ніж у 1042)."""
        tractor = Tractor.objects.create(carrier=self.zl, make_model="DAF XF", plate="AE7199KT",
                                         vin="XLRTEH4300G123456", reg_cert_number="СХЕ 999001")
        trailer = Trailer.objects.create(carrier=self.zl, make_model="Krone", plate="AE2299XT", body="tent",
                                         capacity_t=Decimal("26"), reg_cert_number="СХЕ 999002")
        driver = Driver.objects.create(carrier=self.zl, last_name="Тентенко", first_name="Іван", phone="+380670009999",
                                       license_number="ДНА 999999", license_categories="C, CE",
                                       license_valid_to=self.today + datetime.timedelta(days=900))
        start = self.today - datetime.timedelta(days=1)
        DriverAssignment.objects.create(tractor=tractor, driver=driver, date_from=start)
        TrailerCoupling.objects.create(tractor=tractor, trailer=trailer, date_from=start)
        return tractor, trailer, driver


class CrewChangeTests(ChangeBase):
    def test_dispatcher_replaces_tractor_before_loading(self):
        """Той самий тип кузова: заміна діє одразу, замовник і керівник перевізника дізнаються."""
        director = self.colleague("director@zernolog.example", self.zl, P.DIRECTOR)
        self.login(ZL)
        old_driver = self.planned.driver
        r = self.crew(self.planned, self.zl1)
        self.assertEqual(r.status_code, 201, r.content)
        self.planned.refresh_from_db()
        self.assertEqual(self.planned.tractor, self.zl1)
        self.assertEqual(self.planned.trailer.plate, "AE2201XT")
        self.assertEqual(self.planned.driver.last_name, "Савчук")
        req = R.objects.get(trip=self.planned)
        self.assertEqual((req.state, req.approver_side, req.after_loading), (R.State.APPROVED, "", False))
        self.assertIsNotNone(req.applied_at)
        self.assertEqual(req.old_driver, old_driver)
        self.assertEqual({c["field"] for c in req.changes}, {"tractor", "trailer", "driver"})
        self.assertTrue(TripEvent.objects.filter(trip=self.planned, note__startswith="Заміна екіпажу").exists())
        # сповіщення: замовнику, відправнику (ще не завантажено), одержувачу, керівнику перевізника; автору — ні
        ttn = Trip.objects.get(allocation__order__number=1042, seq=10).ttn_number
        notes = Notification.objects.filter(kind=Notification.Kind.CHANGE_DECIDED,
                                            text__startswith=f"Заміна в рейсі ТТН {ttn}")
        self.assertTrue(notes.filter(user__email=AGRO).exists())
        self.assertTrue(notes.filter(user__email=NYVA).exists())
        self.assertTrue(notes.filter(user__email=TERMINAL).exists())
        self.assertTrue(notes.filter(user=director).exists())
        self.assertFalse(notes.filter(user__email=ZL).exists())
        # картка: історія з відміткою, нового запиту на заміну ще можна подати
        data = self.state(self.planned).json()
        self.assertEqual(data["items"][0]["state"], "approved")
        self.assertTrue(data["can_request_crew"])

    def test_accountant_cannot_replace_but_solo_company_can(self):
        buh = self.colleague("buh@zernolog.example", self.zl, P.ACCOUNTANT)
        self.login(buh)
        self.assertEqual(self.crew(self.planned, self.zl1).status_code, 403)
        self.assertFalse(self.state(self.planned).json()["can_request_crew"])
        # Компанія з однієї людини може все — навіть коли її посада «бухгалтер»
        Membership.objects.filter(user=buh).update(is_active=False)
        Membership.objects.filter(user__email=ZL).update(position=P.ACCOUNTANT)
        self.login(ZL)
        self.assertEqual(self.crew(self.planned, self.zl1).status_code, 201)

    def test_only_carrier_of_trip_and_own_fleet(self):
        self.login(AGRO)
        self.assertEqual(self.crew(self.planned, self.zl1).status_code, 403)
        self.login(PT)  # чужий рейс — «не знайдено»; чужий тягач — теж
        self.assertEqual(self.crew(self.planned, self.zl1).status_code, 404)
        self.login(ZL)
        pt_tractor = Tractor.objects.get(plate="BH2731EK")
        self.assertEqual(self.crew(self.planned, pt_tractor).status_code, 404)

    def test_binding_required(self):
        """Новий екіпаж — з чинною прив'язкою: без зчеплення причепа заміни немає."""
        TrailerCoupling.objects.filter(tractor=self.zl1).delete()
        self.login(ZL)
        r = self.crew(self.planned, self.zl1)
        self.assertEqual(r.status_code, 400)
        self.assertIn("не зчеплено причіп", r.json()["detail"])
        self.assertFalse(R.objects.exists())

    def test_same_crew_rejected(self):
        self.login(ZL)
        r = self.crew(self.planned, self.planned.tractor)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Нічого не змінюється", r.json()["detail"])

    def test_other_body_needs_customer_consent(self):
        tractor, trailer, driver = self.tent_crew()
        dispatcher = self.colleague("dispatch2@agro-shid.example", self.agro, P.DISPATCHER)
        self.login(ZL)
        r = self.crew(self.planned, tractor, reason="Зерновози зайняті")
        self.assertEqual(r.status_code, 201, r.content)
        req = R.objects.get(trip=self.planned)
        self.assertEqual((req.state, req.approver_side), (R.State.PENDING, R.Side.CUSTOMER))
        self.assertIsNotNone(req.deadline)
        self.planned.refresh_from_db()
        self.assertNotEqual(self.planned.tractor, tractor)  # поки не погоджено — екіпаж старий
        self.assertTrue(Notification.objects.filter(user__email=AGRO, kind=Notification.Kind.CHANGE_REQUESTED,
                                                    text__contains="Потрібна ваша згода").exists())
        # перевізник сам собі не погоджує; диспетчер замовника — не має права рішення
        self.assertEqual(self.act(req, "approve").status_code, 403)
        self.login(dispatcher)
        self.assertEqual(self.act(req, "approve").status_code, 403)
        self.login(AGRO)
        data = self.state(self.planned).json()
        self.assertTrue(data["items"][0]["can_approve"])
        r = self.act(req, "approve")
        self.assertEqual(r.status_code, 200, r.content)
        self.planned.refresh_from_db()
        self.assertEqual((self.planned.tractor, self.planned.trailer, self.planned.driver), (tractor, trailer, driver))
        req.refresh_from_db()
        self.assertEqual(req.state, R.State.APPROVED)
        self.assertTrue(Notification.objects.filter(user__email=ZL, kind=Notification.Kind.CHANGE_DECIDED).exists())

    def test_reject_needs_reason_and_keeps_crew(self):
        tractor, *_ = self.tent_crew()
        self.login(ZL)
        self.crew(self.planned, tractor)
        req = R.objects.get(trip=self.planned)
        self.login(AGRO)
        self.assertEqual(self.act(req, "reject").status_code, 400)
        r = self.act(req, "reject", "Потрібен лише зерновоз")
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.state, R.State.REJECTED)
        self.assertNotEqual(Trip.objects.get(pk=self.planned.pk).tractor, tractor)
        self.assertTrue(Notification.objects.filter(user__email=ZL, text__contains="Потрібен лише зерновоз").exists())

    def test_withdraw_by_author_only(self):
        tractor, *_ = self.tent_crew()
        self.login(ZL)
        self.crew(self.planned, tractor)
        req = R.objects.get(trip=self.planned)
        self.login(AGRO)
        self.assertEqual(self.act(req, "withdraw").status_code, 403)
        self.login(ZL)
        self.assertEqual(self.act(req, "withdraw").status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.state, R.State.WITHDRAWN)

    def test_pending_crew_expires(self):
        tractor, *_ = self.tent_crew()
        self.login(ZL)
        self.crew(self.planned, tractor)
        R.objects.update(deadline=timezone.now() - datetime.timedelta(minutes=1))
        self.login(AGRO)
        data = self.state(self.planned).json()  # «ліниво» при відкритті
        self.assertEqual(data["items"][0]["state"], "expired")
        self.assertNotEqual(Trip.objects.get(pk=self.planned.pk).tractor, tractor)

    def test_in_transit_driver_change_is_ttn_mark_and_moves_driver_link(self):
        """У дорозі: новий водій на тому самому тягачі; ТТН не переписується; посилання переходить."""
        trip = self.in_transit
        old_driver = trip.driver
        ttn_before = dict(trip.ttn_data)
        new_driver = Driver.objects.get(license_number="ОДА 603318")  # Бондар, вільний
        DriverAssignment(tractor=trip.tractor, driver=new_driver, date_from=self.today).save()
        old_token = DriverAccess.issue(old_driver)
        new_token = DriverAccess.issue(new_driver)
        self.assertIn(trip.id, [t["id"] for t in self.client.get(f"/api/driver/{old_token}/").json()["trips"]])

        self.login(PT)
        r = self.crew(trip, trip.tractor, reason="Водій захворів")
        self.assertEqual(r.status_code, 201, r.content)
        trip.refresh_from_db()
        self.assertEqual(trip.driver, new_driver)
        self.assertEqual(trip.ttn_data, ttn_before)  # ТТН не переписано
        req = R.objects.get(trip=trip)
        self.assertTrue(req.after_loading)
        self.assertEqual([c["field"] for c in req.changes], ["driver"])
        # старий водій більше не бачить рейс і не може діяти; новий — бачить, із заміною
        self.assertNotIn(trip.id, [t["id"] for t in self.client.get(f"/api/driver/{old_token}/").json()["trips"]])
        r = self.client.post(f"/api/driver/{old_token}/trips/{trip.id}/arrive_unloading/", {},
                             content_type="application/json")
        self.assertEqual(r.status_code, 404)
        mine = [t for t in self.client.get(f"/api/driver/{new_token}/").json()["trips"] if t["id"] == trip.id]
        self.assertEqual(len(mine), 1)
        self.assertIn("Бондар", mine[0]["crew_changes"][0]["text"])
        self.assertNotIn(old_driver.license_number, mine[0]["crew_changes"][0]["text"])
        # картка рейсу показує відмітку «після завантаження»
        self.assertTrue(self.state(trip).json()["items"][0]["after_loading"])

    def test_in_transit_trailer_cannot_change(self):
        trip = self.in_transit
        other = Trailer.objects.get(plate="BH4420XO")
        self.login(PT)
        r = self.crew(trip, trip.tractor, trailer=other.id)
        self.assertEqual(r.status_code, 400)

    def test_new_driver_without_link_reminds_carrier(self):
        director = self.colleague("director@zernolog.example", self.zl, P.DIRECTOR)
        self.login(ZL)
        self.crew(self.planned, self.zl1)
        self.assertTrue(Notification.objects.filter(user=director, text__contains="немає діючого посилання").exists())

    def test_not_after_unloading_started(self):
        self.login(PT)
        trip = Trip.objects.get(allocation__order__number=1042, seq=6)  # на вивантаженні
        r = self.crew(trip, trip.tractor)
        self.assertEqual(r.status_code, 400)


class CancelTests(ChangeBase):
    def setUp(self):
        self.order = self.planned.order

    def set_trip_day(self, day):
        Trip.objects.filter(pk=self.planned.pk).update(date=day)
        self.planned.refresh_from_db()

    def test_customer_cancel_late_with_compensation(self):
        self.order.idle_run_percent = Decimal("20")
        self.order.save(update_fields=["idle_run_percent"])
        self.set_trip_day(self.today)  # завантаження сьогодні о 08:00 — менш ніж за 12 год
        zl_logist = self.colleague("logist@zernolog.example", self.zl, P.LOGIST)
        self.login(AGRO)
        preview = self.state(self.planned).json()["cancel_preview"]
        self.assertTrue(preview["due"])
        freight = changes.trip_freight(self.planned)
        expected = (freight * Decimal("0.2")).quantize(Decimal("0.01"))
        self.assertEqual(Decimal(str(preview["amount"])), expected)
        r = self.cancel(self.planned)
        self.assertEqual(r.status_code, 201, r.content)
        req = R.objects.get(trip=self.planned, kind=R.Kind.CANCEL)
        self.assertEqual((req.state, req.approver_side), (R.State.PENDING, R.Side.CARRIER))
        self.assertEqual(req.compensation_amount, expected)
        # перевізник із правом сум бачить компенсацію в сповіщенні; диспетчер — ні
        self.assertTrue(Notification.objects.filter(user=zl_logist, text__contains="Компенсація").exists())
        self.assertTrue(Notification.objects.filter(user__email=ZL, kind=Notification.Kind.CHANGE_REQUESTED).exists())
        self.assertFalse(Notification.objects.filter(user__email=ZL, text__contains="Компенсація").exists())
        # диспетчер перевізника не підтверджує (суми); логіст — так
        self.login(ZL)
        self.assertEqual(self.act(req, "approve").status_code, 403)
        self.assertIsNone(self.state(self.planned).json()["items"][0]["compensation_amount"])
        self.login(zl_logist)
        r = self.act(req, "approve")
        self.assertEqual(r.status_code, 200, r.content)
        self.planned.refresh_from_db()
        self.assertEqual(self.planned.status, S.CANCELLED)
        self.assertTrue(Notification.objects.filter(user__email=NYVA, text__contains="скасовано").exists())
        self.assertFalse(Notification.objects.filter(user__email=NYVA, text__contains="Компенсація").exists())

    def test_early_cancel_without_compensation(self):
        self.order.idle_run_percent = Decimal("20")
        self.order.save(update_fields=["idle_run_percent"])
        self.set_trip_day(self.today + datetime.timedelta(days=3))
        self.login(AGRO)
        self.assertFalse(self.state(self.planned).json()["cancel_preview"]["due"])
        self.cancel(self.planned)
        self.assertIsNone(R.objects.get(trip=self.planned).compensation_amount)

    def test_no_percent_no_compensation(self):
        self.set_trip_day(self.today)
        comp = changes.cancel_compensation(self.planned)
        self.assertFalse(comp["due"])
        self.assertIsNone(comp["amount"])

    def test_compensation_by_time(self):
        self.order.idle_run_percent = Decimal("10")
        self.order.save(update_fields=["idle_run_percent"])
        start = changes.loading_start(self.planned)
        self.assertFalse(changes.cancel_compensation(self.planned, now=start - datetime.timedelta(hours=13))["due"])
        self.assertTrue(changes.cancel_compensation(self.planned, now=start - datetime.timedelta(hours=11))["due"])

    def test_who_can_cancel(self):
        buh = self.colleague("buh@agro-shid.example", self.agro, P.ACCOUNTANT)
        self.login(buh)
        self.assertEqual(self.cancel(self.planned).status_code, 403)
        self.login(ZL)  # перевізник скасовує свій рейс іншою кнопкою, не запитом
        self.assertEqual(self.cancel(self.planned).status_code, 403)
        self.login(NYVA)
        self.assertEqual(self.cancel(self.planned).status_code, 403)
        self.assertFalse(self.state(self.planned).json()["can_request_cancel"])

    def test_not_after_loading(self):
        self.login(AGRO)
        r = self.cancel(self.in_transit)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.cancel(self.loading).status_code, 201)  # на завантаженні, ще не завантажено

    def test_carrier_rejects(self):
        self.login(AGRO)
        self.cancel(self.planned)
        req = R.objects.get(trip=self.planned)
        self.login(ZL)  # компанія з однієї людини — може все
        self.assertEqual(self.act(req, "reject", "Машина вже виїхала").status_code, 200)
        self.assertEqual(Trip.objects.get(pk=self.planned.pk).status, S.PLANNED)

    def test_silence_means_cancelled(self):
        self.login(AGRO)
        self.cancel(self.planned)
        R.objects.update(deadline=timezone.now() - datetime.timedelta(minutes=1))
        self.assertEqual(expire_change_requests(), 1)  # фонова задача (Celery) — та сама функція
        req = R.objects.get(trip=self.planned)
        self.assertEqual(req.state, R.State.APPROVED)
        self.assertIn("не відповів", req.decision_note)
        self.assertEqual(Trip.objects.get(pk=self.planned.pk).status, S.CANCELLED)

    def test_expired_after_loading_is_not_applied(self):
        self.login(AGRO)
        self.cancel(self.loading)
        Trip.objects.filter(pk=self.loading.pk).update(status=S.IN_TRANSIT)
        R.objects.update(deadline=timezone.now() - datetime.timedelta(minutes=1))
        changes.expire_overdue()
        self.assertEqual(R.objects.get(trip=self.loading).state, R.State.EXPIRED)
        self.assertEqual(Trip.objects.get(pk=self.loading.pk).status, S.IN_TRANSIT)

    def test_cancel_withdraws_pending_crew(self):
        tractor, *_ = self.tent_crew()
        self.login(ZL)
        self.crew(self.planned, tractor)
        self.login(AGRO)
        self.cancel(self.planned)
        cancel = R.objects.get(trip=self.planned, kind=R.Kind.CANCEL)
        self.login(ZL)
        self.act(cancel, "approve")
        self.assertEqual(R.objects.get(trip=self.planned, kind=R.Kind.CREW).state, R.State.WITHDRAWN)

    def test_carrier_cancel_trip_withdraws_requests(self):
        self.login(AGRO)
        self.cancel(self.planned)
        self.login(ZL)
        self.client.post(reverse("api:trip-cancel", args=[self.planned.id]), {}, content_type="application/json")
        self.assertEqual(R.objects.get(trip=self.planned).state, R.State.WITHDRAWN)

    def test_one_pending_per_kind_and_badge(self):
        self.login(AGRO)
        self.cancel(self.planned)
        r = self.cancel(self.planned)
        self.assertEqual(r.status_code, 400)
        rows = self.client.get(reverse("api:trip-list"), {"limit": 50}).json()
        rows = rows["results"] if isinstance(rows, dict) else rows
        badge = {t["ttn_number"]: t["pending_changes"] for t in rows}
        self.assertEqual(badge[Trip.objects.get(allocation__order__number=1042, seq=10).ttn_number], 1)
        self.assertEqual(badge[Trip.objects.get(allocation__order__number=1042, seq=9).ttn_number], 0)
        self.assertEqual(self.client.get(reverse("api:trip-detail", args=[self.planned.id])).json()["pending_changes"], 1)

    def test_redirect_needs_point(self):
        """Переадресація (задача 2.6) — без нової точки з довідника запит не подається (докладно — test_redirect)."""
        self.login(AGRO)
        r = self.client.post(reverse("api:trip-changes", args=[self.planned.id]), {"kind": "redirect", "reason": "x"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_shipper_sees_requests_without_amount(self):
        self.order.idle_run_percent = Decimal("20")
        self.order.save(update_fields=["idle_run_percent"])
        self.set_trip_day(self.today)
        self.login(AGRO)
        self.cancel(self.planned)
        self.login(NYVA)
        item = self.state(self.planned).json()["items"][0]
        self.assertEqual(item["kind"], "cancel")
        self.assertIsNone(item["compensation_amount"])
        self.assertFalse(item["can_approve"])

    def test_order_field_in_api(self):
        self.login(AGRO)
        data = self.client.get(reverse("api:order-detail", args=[self.order.id])).json()
        self.assertIn("idle_run_percent", data)
        self.assertIsNone(data["idle_run_percent"])
