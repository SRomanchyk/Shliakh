"""Захищена роздача файлів media/: жодного файлу без перевірки доступу."""

import datetime
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from companies.models import Company, CompanyDocument
from trips.models import Trip, TripEvent

ZL = "dispatch@zernolog.example"            # перевізник Зерно-Логістик
DK = "dispatch@dnipro-cargo.example"        # інший перевізник
TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-media-")
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def body(response) -> bytes:
    return b"".join(response.streaming_content) if response.streaming else response.content


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class ProtectedMediaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.zl = Company.objects.get(code="99000109")
        cls.trip = Trip.objects.filter(allocation__carrier=cls.zl).first()
        cls.event = TripEvent(trip=cls.trip, kind=TripEvent.Kind.PHOTO, at=timezone.now(), note="талон")
        cls.event.photo.save("talon.png", ContentFile(PNG))
        cls.doc = CompanyDocument(company=cls.zl, kind=CompanyDocument._meta.get_field("kind").choices[0][0],
                                  number="1", valid_to=datetime.date(2030, 1, 1))
        cls.doc.file.save("statut.pdf", ContentFile(b"%PDF-1.4 test"))
        User = get_user_model()
        cls.staff = User.objects.create_user("operator@shliakh.example", "x", is_staff=True, is_superuser=True)
        cls.outsider = User.objects.create_user("nobody@example.com", "x")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    # --- Пряма роздача media/ вимкнена ---

    @override_settings(DEBUG=True)
    def test_no_direct_media_url_even_in_debug(self):
        self.login(ZL)
        self.assertEqual(self.client.get("/media/" + self.event.photo.name).status_code, 404)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get("/media/" + self.doc.file.name).status_code, 404)

    # --- Фото з журналу рейсу (кабінет) ---

    def test_trip_photo_for_participant_only(self):
        url = reverse("api:trip-event-photo", args=[self.event.pk])
        self.assertIn(self.client.get(url).status_code, (401, 403))  # анонім
        self.login(DK)
        self.assertEqual(self.client.get(url).status_code, 404)  # чужий перевізник — «не знайдено»
        self.login(ZL)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body(r), PNG)
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        customer = self.trip.allocation.order.customer.memberships.filter(is_active=True).first().user
        self.client.force_login(customer)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_company_document_for_own_company_only(self):
        url = reverse("api:company-document-file", args=[self.doc.pk])
        self.assertIn(self.client.get(url).status_code, (401, 403))
        self.login(DK)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.login(ZL)
        self.assertEqual(body(self.client.get(url)), b"%PDF-1.4 test")

    # --- Адмінка: лише оператору ---

    def test_file_url_points_to_staff_route(self):
        url = self.doc.file.url
        self.assertTrue(url.startswith("/admin/files/"), url)
        self.assertNotIn("/media/", url)

    def test_staff_route_for_staff_only(self):
        url = self.event.photo.url
        self.assertEqual(self.client.get(url).status_code, 404)  # анонім
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.login(ZL)  # учасник рейсу, але не оператор — через службовий маршрут теж ні
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.staff)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body(r), PNG)

    def test_staff_route_rejects_path_outside_media(self):
        self.client.force_login(self.staff)
        for name in ["../manage.py", "..%2Fmanage.py", "nope.png"]:
            self.assertEqual(self.client.get("/admin/files/" + name).status_code, 404, name)

    def test_admin_page_links_to_protected_route(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("admin:companies_companydocument_change", args=[self.doc.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.doc.file.url)
        self.assertNotContains(r, "/media/")
        self.assertEqual(body(self.client.get(self.doc.file.url)), b"%PDF-1.4 test")

    # --- Як віддається файл ---

    def test_unsafe_types_downloaded_not_shown(self):
        svg = TripEvent(trip=self.trip, kind=TripEvent.Kind.PHOTO, at=timezone.now())
        svg.photo.save("x.svg", ContentFile(b"<svg onload='alert(1)'/>"))
        self.login(ZL)
        r = self.client.get(reverse("api:trip-event-photo", args=[svg.pk]))
        self.assertTrue(r["Content-Disposition"].startswith("attachment"), r["Content-Disposition"])
        r = self.client.get(reverse("api:trip-event-photo", args=[self.event.pk]))
        self.assertTrue(r["Content-Disposition"].startswith("inline"), r["Content-Disposition"])

    @override_settings(MEDIA_SERVE="nginx", MEDIA_ACCEL_PREFIX="/protected-media/")
    def test_nginx_mode_sends_header_only(self):
        self.login(ZL)
        r = self.client.get(reverse("api:trip-event-photo", args=[self.event.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Accel-Redirect"], "/protected-media/" + self.event.photo.name)
        self.assertEqual(r.content, b"")
        self.login(DK)
        r = self.client.get(reverse("api:trip-event-photo", args=[self.event.pk]))
        self.assertEqual(r.status_code, 404)
        self.assertNotIn("X-Accel-Redirect", r)

    @override_settings(MEDIA_SERVE="sendfile")
    def test_sendfile_mode(self):
        self.client.force_login(self.staff)
        r = self.client.get(self.doc.file.url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Sendfile"], self.doc.file.path)
        self.assertEqual(r.content, b"")
