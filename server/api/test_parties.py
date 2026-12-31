"""Хвиля Д-1: що бачать відправник і одержувач, телефон водія, кнопки складів
(«Машина не відповідає ТТН», «Затримка відвантаження», «Відмовити в прийманні»)."""

import datetime
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from companies.models import Membership
from notifications.models import Notification
from tracking.services import record_position
from trips import services as trip_services
from trips.models import SiteReport, Trip, TripEvent

AGRO = "logist@agro-shid.example"        # замовник 1042
NYVA = "agronom@nyva.example"            # відправник 1042
TERMINAL = "terminal@chzt.example"       # одержувач 1042
TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-parties-")
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")
S = Trip.Status
K = Notification.Kind


def photo():
    return SimpleUploadedFile("car.png", PNG, content_type="image/png")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class PartiesTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.planned = Trip.objects.get(allocation__order__number=1042, seq=10)
        cls.loading = Trip.objects.get(allocation__order__number=1042, seq=9)
        cls.in_transit = Trip.objects.get(allocation__order__number=1042, seq=7)
        o = cls.planned.order
        cls.customer, cls.shipper, cls.consignee = o.customer, o.shipper, o.consignee
        # передумова тестів: у замовленні 1042 замовник, відправник і одержувач — різні компанії
        assert len({cls.customer.pk, cls.shipper.pk, cls.consignee.pk}) == 3

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def login(self, who):
        if isinstance(who, str):
            user = get_user_model().objects.get(email=who)
        else:  # компанія
            user = Membership.objects.filter(company=who, is_active=True).first().user
        self.client.force_login(user)
        return user

    def carrier_of(self, trip):
        return trip.allocation.carrier

    def detail(self, trip):
        return self.client.get(reverse("api:trip-detail", args=[trip.id]))

    def ttns(self, **params):
        r = self.client.get(reverse("api:trip-list"), params)
        return {t["ttn_number"] for t in r.json()}


class ShipperVisibilityTests(PartiesTestBase):
    def test_shipper_does_not_see_trip_after_loaded(self):
        self.login(NYVA)
        self.assertIn(self.loading.ttn_number, self.ttns())
        trip_services.load(self.loading, 25, "Т-1")
        self.assertNotIn(self.loading.ttn_number, self.ttns())
        self.assertNotIn(self.loading.ttn_number, self.ttns(status="loading,in_transit,unloading"))  # карта
        # але в історії «Відвантажено» — з вагою й ТТН, без карти
        self.assertIn(self.loading.ttn_number, self.ttns(scope="shipped"))
        self.assertNotIn(self.planned.ttn_number, self.ttns(scope="shipped"))
        record_position(Trip.objects.get(pk=self.loading.pk), 48.5, 33.1)
        data = self.detail(self.loading).json()
        self.assertEqual(float(data["loaded_t"]), 25)
        self.assertTrue(data["ttn_fixed"])
        self.assertIsNone(data["position"])
        self.assertEqual(data["track"], [])
        self.assertIsNone(data["eta"])
        self.assertIsNone(data["remaining_km"])

    def test_customer_still_sees_position_after_loaded(self):
        trip_services.load(self.loading, 25, "Т-1")
        record_position(Trip.objects.get(pk=self.loading.pk), 48.5, 33.1)
        self.login(AGRO)
        self.assertIsNotNone(self.detail(self.loading).json()["position"])

    def test_shipper_journal_stops_at_departure_but_can_sign(self):
        trip_services.load(self.loading, 25, "Т-1")
        trip_services.report_delay(Trip.objects.get(pk=self.loading.pk), 30, "Ремонт дороги")
        self.login(NYVA)
        events = self.detail(self.loading).json()["events"]
        self.assertFalse([e for e in events if e["kind"] == "delay"])
        r = self.client.post(reverse("api:trip-step", args=[self.loading.id, "sign"]))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(any("підписав вантажовідправник" in e["note"] for e in r.json()["events"]))

    def test_shipper_gets_no_notifications_after_departure(self):
        trip_services.load(self.loading, 25, "Т-1")
        trip = Trip.objects.get(pk=self.loading.pk)
        from notifications import events as notify
        Notification.objects.all().delete()
        notify.delay(trip, 30, "Ремонт дороги")
        trip_services.arrive_unloading(trip)
        notify.trip_progress(trip, "arrive_unloading")
        self.assertFalse(Notification.objects.filter(company=self.shipper).exists())
        self.assertTrue(Notification.objects.filter(company=self.consignee).exists())

    def test_shipper_who_is_customer_sees_everything(self):
        # компанія-відправник, яка водночас замовник, бачить рейс за роллю замовника
        order = self.loading.order
        type(order).objects.filter(pk=order.pk).update(customer=self.shipper)
        trip_services.load(self.loading, 25, "Т-1")
        self.login(NYVA)
        self.assertIn(self.loading.ttn_number, self.ttns())


class ConsigneeVisibilityTests(PartiesTestBase):
    def test_consignee_does_not_see_planned_trip(self):
        self.login(TERMINAL)
        self.assertNotIn(self.planned.ttn_number, self.ttns())
        self.assertNotIn(self.loading.ttn_number, self.ttns())
        self.assertEqual(self.detail(self.planned).status_code, 404)
        self.assertIn(self.in_transit.ttn_number, self.ttns())
        trip_services.load(self.loading, 25, "Т-1")
        self.assertIn(self.loading.ttn_number, self.ttns())
        self.assertEqual(self.detail(self.loading).status_code, 200)

    def test_forecast_counts_without_numbers(self):
        Trip.objects.filter(pk__in=[self.planned.pk, self.loading.pk]).update(date=timezone.localdate())
        self.login(TERMINAL)
        rows = self.client.get(reverse("api:trip-forecast")).json()
        today = [r for r in rows if r["date"] == timezone.localdate().isoformat()]
        self.assertEqual(sum(r["trips"] for r in today), Trip.objects.filter(
            allocation__order__consignee=self.consignee, date=timezone.localdate(),
            status__in=[S.PLANNED, S.LOADING]).count())
        self.assertNotIn("ttn_number", str(rows))
        # постороннім — порожньо
        self.login(NYVA)
        self.assertEqual(self.client.get(reverse("api:trip-forecast")).json(), [])


class DriverContactsTests(PartiesTestBase):
    def test_phone_and_license(self):
        trip = self.in_transit
        checks = [
            (self.carrier_of(trip), True, True),
            (self.customer, True, False),
            (self.consignee, False, False),
        ]
        for company, phone, license_ in checks:
            with self.subTest(company=str(company)):
                self.login(company)
                driver = self.detail(trip).json()["driver"]
                self.assertIn("name", driver)
                self.assertEqual("phone" in driver, phone)
                self.assertEqual("license" in driver, license_)
                listed = next(t for t in self.client.get(reverse("api:trip-list")).json() if t["id"] == trip.id)
                self.assertEqual("phone" in listed["driver"], phone)

    def test_shipper_sees_name_only_and_draft_ttn_without_license(self):
        self.login(NYVA)
        data = self.detail(self.planned).json()
        self.assertNotIn("phone", data["driver"])
        self.assertNotIn("license", data["driver"])
        self.assertEqual(data["ttn"]["driver"]["license"], "")  # чернетка ТТН — без номера посвідчення
        self.login(self.carrier_of(self.planned))
        self.assertTrue(self.detail(self.planned).json()["ttn"]["driver"]["license"])

    def test_fixed_ttn_keeps_license_as_the_form_requires(self):
        self.login(TERMINAL)
        self.assertTrue(self.detail(self.in_transit).json()["ttn"]["driver"]["license"])


class SiteReportTests(PartiesTestBase):
    def report(self, trip, kind, reason, **extra):
        return self.client.post(reverse("api:trip-site-report", args=[trip.id]),
                                {"kind": kind, "reason": reason, **extra})

    def test_mismatch_author_hidden_from_carrier(self):
        self.login(NYVA)
        r = self.report(self.loading, "mismatch", "other_plate", note="Номер тягача АА0000АА", photo=photo())
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "loading")  # статус рейсу не змінюється
        report = SiteReport.objects.get(trip=self.loading)
        self.assertEqual((report.role, report.company), ("shipper", self.shipper))
        self.assertTrue(AuditEntry.objects.filter(action="site_report").exists())

        carrier = self.carrier_of(self.loading)
        self.login(carrier)
        rep = self.detail(self.loading).json()["site_reports"][0]
        self.assertEqual(rep["reason"], "other_plate")
        self.assertIsNone(rep["author"])
        note = Notification.objects.filter(company=carrier, kind=K.INCIDENT).first()
        self.assertIn("не відповідає ТТН", note.text)
        self.assertNotIn(str(self.shipper), note.text)
        self.assertEqual(self.client.get(reverse("api:site-report-photo", args=[report.pk])).status_code, 200)

        self.login(AGRO)
        rep = self.detail(self.loading).json()["site_reports"][0]
        self.assertEqual(rep["author"]["company"]["id"], self.shipper.id)
        self.assertIn(str(self.shipper), Notification.objects.filter(company=self.customer, kind=K.INCIDENT)
                      .first().text)

        # одержувач (інший склад) скарги не бачить, навіть після завантаження
        trip_services.load(self.loading, 25, "Т-1")
        self.login(TERMINAL)
        self.assertEqual(self.detail(self.loading).json()["site_reports"], [])
        self.assertEqual(self.client.get(reverse("api:site-report-photo", args=[report.pk])).status_code, 404)

    def test_mismatch_needs_photo_and_right_moment(self):
        self.login(NYVA)
        self.assertEqual(self.report(self.loading, "mismatch", "other_driver").status_code, 400)
        r = self.report(self.in_transit, "mismatch", "other_driver", photo=photo())
        self.assertIn(r.status_code, (400, 404))  # машина вже поїхала від відправника
        self.login(TERMINAL)
        r = self.report(self.in_transit, "mismatch", "wrong_body", photo=photo())
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(SiteReport.objects.get(trip=self.in_transit).role, "consignee")

    def test_loading_delay_fixes_time_and_fault(self):
        ready = (timezone.now() + datetime.timedelta(hours=20)).replace(microsecond=0)
        self.login(NYVA)
        self.assertEqual(self.report(self.loading, "loading_delay", "not_ready").status_code, 400)  # без часу
        r = self.report(self.loading, "loading_delay", "not_ready", ready_at=ready.isoformat(),
                        note="Сушарка не встигла")
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertIsNotNone(data["idle"]["loading"]["shipper_fault_since"])
        self.assertTrue(TripEvent.objects.filter(trip=self.loading, kind=TripEvent.Kind.LOADING_ISSUE,
                                                 note__contains="з вини відправника").exists())
        got = set(Notification.objects.filter(kind=K.INCIDENT).values_list("company_id", flat=True))
        self.assertEqual(got, {self.carrier_of(self.loading).id, self.customer.id})
        # одержувач затримки відвантаження не робить
        trip_services.load(self.loading, 25, "Т-1")
        self.login(TERMINAL)
        self.assertEqual(self.report(self.loading, "loading_delay", "not_ready",
                                     ready_at=ready.isoformat()).status_code, 403)

    def test_refusal_by_consignee_only_after_arrival(self):
        self.login(TERMINAL)
        r = self.report(self.in_transit, "refusal", "quality", note="Вологість 16 %", photo=photo())
        self.assertEqual(r.status_code, 400)  # ще в дорозі
        trip_services.arrive_unloading(self.in_transit)
        r = self.report(self.in_transit, "refusal", "quality", note="Вологість 16 %", photo=photo())
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "unloading")  # рейс не скасовується
        notes = Notification.objects.filter(kind=K.INCIDENT)
        self.assertEqual(set(notes.values_list("company_id", flat=True)),
                         {self.carrier_of(self.in_transit).id, self.customer.id})
        self.assertTrue(all(n.urgent for n in notes))
        self.assertTrue(TripEvent.objects.filter(trip=self.in_transit, kind=TripEvent.Kind.UNLOADING_ISSUE).exists())

    def test_shipper_cannot_refuse_and_outsider_gets_404(self):
        self.login(NYVA)
        self.assertEqual(self.report(self.loading, "refusal", "quality", photo=photo()).status_code, 403)
        self.login(self.carrier_of(self.loading))
        self.assertEqual(self.report(self.loading, "mismatch", "other_plate", photo=photo()).status_code, 403)
