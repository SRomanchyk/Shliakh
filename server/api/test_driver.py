"""Мобільна сторінка водія: доступ лише за чинним посиланням і лише до своїх рейсів."""

import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from fleet.models import Driver, DriverAccess
from trips.models import Trip, TripEvent

ZL = "dispatch@zernolog.example"
DK = "dispatch@dnipro-cargo.example"
TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-media-")

# 1×1 піксель PNG
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class DriverAppTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.filter(allocation__carrier__code="99000109", status=Trip.Status.PLANNED).first()
        cls.driver = cls.trip.driver
        cls.other_trip = Trip.objects.exclude(driver=cls.driver).filter(status=Trip.Status.PLANNED).first()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def invite(self, driver=None, email=ZL):
        self.client.force_login(get_user_model().objects.get(email=email))
        r = self.client.post(reverse("api:driver-invite", args=[(driver or self.driver).id]))
        self.client.logout()
        return r

    def token(self):
        r = self.invite()
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["path"].removeprefix("/d/")

    def home(self, token):
        return self.client.get(reverse("api:driver-home", args=[token]))

    def step(self, token, step, data=None, trip=None, **kw):
        return self.client.post(
            reverse("api:driver-step", args=[token, (trip or self.trip).id, step]), data or {}, **kw
        )

    def test_only_own_carrier_can_invite(self):
        self.assertEqual(self.invite(email=DK).status_code, 404)

    def test_token_is_stored_only_as_hash(self):
        token = self.token()
        acc = DriverAccess.objects.get(driver=self.driver)
        self.assertNotEqual(acc.token_hash, token)
        self.assertEqual(acc.token_hash, DriverAccess.hash(token))

    def test_home_lists_only_own_trips(self):
        token = self.token()
        data = self.home(token).json()
        self.assertEqual(data["driver"]["name"], self.driver.full_name)
        own = set(Trip.objects.filter(driver=self.driver, status__in=["planned", "loading", "in_transit", "unloading"])
                  .values_list("id", flat=True))
        self.assertEqual({t["id"] for t in data["trips"]}, own)
        self.assertNotIn("phone", str(data["trips"][0]["from"]).lower().replace("contact_phone", ""))

    def test_bad_revoked_and_replaced_links(self):
        self.assertEqual(self.home("not-a-real-token").status_code, 404)
        old = self.token()
        new = self.token()  # нове посилання скасовує старе
        self.assertEqual(self.home(old).status_code, 404)
        self.assertEqual(self.home(new).status_code, 200)
        self.client.force_login(get_user_model().objects.get(email=ZL))
        self.client.post(reverse("api:driver-revoke", args=[self.driver.id]))
        self.client.logout()
        self.assertEqual(self.home(new).status_code, 404)

    def test_inactive_driver_loses_access(self):
        token = self.token()
        Driver.objects.filter(pk=self.driver.pk).update(is_active=False)
        self.assertEqual(self.home(token).status_code, 404)

    def test_full_trip_from_phone(self):
        token = self.token()
        j = {"content_type": "application/json"}
        self.assertEqual(self.step(token, "load", {"weight": "25"}, **j).status_code, 400)  # спершу «Я на місці»
        self.assertEqual(self.step(token, "arrive_loading").json()["status"], "loading")
        self.assertEqual(self.step(token, "load", {"weight": "abc"}, **j).status_code, 400)
        r = self.step(token, "load", {"weight": "24,9", "ticket": "T-77"}, **j)
        self.assertEqual(r.json()["status"], "in_transit", r.content)
        self.assertEqual(r.json()["loaded_t"], 24.9)
        lp = self.trip.order.loading_point
        r = self.step(token, "position", {"lat": float(lp.lat) - 0.3, "lng": float(lp.lng) - 0.3, "speed_kmh": 71.6}, **j)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.step(token, "delay", {"minutes": 40, "reason": "Черга на заправці"}, **j).status_code, 200)
        self.assertEqual(self.step(token, "arrive_unloading").json()["status"], "unloading")
        r = self.step(token, "deliver", {"weight": "24.82", "ticket": "P-12"}, **j)
        self.assertEqual(r.json()["status"], "delivered")
        kinds = set(TripEvent.objects.filter(trip=self.trip).values_list("kind", flat=True))
        self.assertTrue({"status", "delay"} <= kinds)

    def test_position_only_during_trip(self):
        token = self.token()
        r = self.step(token, "position", {"lat": 49.5, "lng": 34.5}, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # рейс ще заплановано — геолокацію не пишемо
        self.assertEqual(self.step(token, "position", {}, content_type="application/json").status_code, 400)

    def test_foreign_trip_not_found(self):
        token = self.token()
        self.assertEqual(self.step(token, "arrive_loading", trip=self.other_trip).status_code, 404)
        self.assertEqual(self.step(token, "fly").status_code, 404)

    def test_photo_upload(self):
        token = self.token()
        photo = SimpleUploadedFile("ticket.png", PNG, content_type="image/png")
        r = self.step(token, "photo", {"photo": photo, "note": "Талон зважування"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(TripEvent.objects.filter(trip=self.trip, kind="photo", note="Талон зважування").exists())
        text = SimpleUploadedFile("notes.txt", b"hello", content_type="text/plain")
        self.assertEqual(self.step(token, "photo", {"photo": text}).status_code, 400)

    def test_carrier_sees_access_status(self):
        self.token()
        self.client.force_login(get_user_model().objects.get(email=ZL))
        row = next(d for d in self.client.get(reverse("api:driver-list")).json() if d["id"] == self.driver.id)
        self.assertTrue(row["app_access"]["active"])
