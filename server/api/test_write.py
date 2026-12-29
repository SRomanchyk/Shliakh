"""Кожен вносить свої дані сам: автопарк, прив'язки, точки, реквізити (рішення 28.12.2026)."""

import datetime
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditEntry
from companies.models import Company
from fleet.models import Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling
from points.models import Point
from trips.models import Trip

ZL = "dispatch@zernolog.example"            # перевізник Зерно-Логістик
DK = "dispatch@dnipro-cargo.example"        # інший перевізник
NYVA = "agronom@nyva.example"               # відправник
TERMINAL = "terminal@chzt.example"          # одержувач
AGRO = "logist@agro-shid.example"           # лише замовник
TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-media-")
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")

TRACTOR = {
    "make_model": "DAF XF 480", "plate": "ав 1234 ві", "vin": "XLRTEH4300G123456", "year": "2021",
    "reg_cert_number": "САА 111222", "ownership": "own",
}
DRIVER = {
    "last_name": "Петренко", "first_name": "Іван", "phone": "+380670001111", "license_number": "ВХК 999001",
    "license_categories": "b, c, ce", "license_valid_to": "2030-01-01",
}
POINT = {
    "name": "Тік №3", "kind": "threshing", "use": "loading", "street": "вул. Садова", "building": "3",
    "lat": "49.5", "lng": "34.4", "hours": "08:00–20:00", "contact_name": "Ігор", "contact_phone": "+380501112233",
}


def point_payload(**kw):
    """Точка спільного довідника: населений пункт — з демо-набору КАТОТТГ (його створює міграція)."""
    from points.models import Territory
    return {**POINT, "settlement": Territory.objects.get(code="DEMO53010201").pk, **kw}


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class OwnDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.zl = Company.objects.get(code="99000109")
        cls.dk = Company.objects.get(code="99000111")
        cls.nyva = Company.objects.get(code="99000102")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, name, data, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data)

    # --- Автопарк ---

    def test_carrier_adds_tractor_with_scan(self):
        self.login(ZL)
        scan = SimpleUploadedFile("cert.png", PNG, content_type="image/png")
        r = self.post("tractors-create", {**TRACTOR, "reg_cert_scan": scan})
        self.assertEqual(r.status_code, 201, r.content)
        t = Tractor.objects.get(pk=r.json()["id"])
        self.assertEqual((t.carrier, t.plate), (self.zl, "AB1234BI"))
        self.assertTrue(r.json()["has_reg_cert_scan"])
        self.assertTrue(AuditEntry.objects.filter(action="created", company=self.zl, object_id=str(t.pk)).exists())
        self.assertEqual(self.client.get(reverse("api:tractors-scan", args=[t.pk, "reg_cert_scan"])).status_code, 200)
        self.login(DK)
        self.assertEqual(self.client.get(reverse("api:tractors-scan", args=[t.pk, "reg_cert_scan"])).status_code, 404)

    def test_errors_returned_by_field(self):
        self.login(ZL)
        r = self.post("tractors-create", {**TRACTOR, "vin": "123", "ownership": "leasing"})
        self.assertEqual(r.status_code, 400)
        errors = r.json()["errors"]
        self.assertIn("vin", errors)
        self.assertIn("ownership_doc", errors)

    def test_scan_type_and_size_checked(self):
        self.login(ZL)
        bad = SimpleUploadedFile("cert.exe", b"x")
        r = self.post("tractors-create", {**TRACTOR, "reg_cert_scan": bad})
        self.assertEqual(r.status_code, 400)
        self.assertIn("reg_cert_scan", r.json()["errors"])
        big = SimpleUploadedFile("cert.pdf", b"0" * (10 * 1024 * 1024 + 1))
        r = self.post("tractors-create", {**TRACTOR, "reg_cert_scan": big})
        self.assertIn("10 МБ", r.json()["errors"]["reg_cert_scan"][0])

    def test_non_carrier_cannot_add_fleet(self):
        self.login(NYVA)
        self.assertEqual(self.post("tractors-create", TRACTOR).status_code, 403)

    def test_edit_and_retire_own_trailer_only(self):
        trailer = Trailer.objects.filter(carrier=self.zl).first()
        # рейси цього причепа завершено (із незавершеними вивести не дасть — окремий тест нижче)
        Trip.objects.filter(trailer=trailer).update(status=Trip.Status.DELIVERED)
        self.login(DK)
        self.assertEqual(self.post("trailers-update", {"make_model": "Чужий"}, trailer.pk).status_code, 404)
        self.login(ZL)
        r = self.post("trailers-update", {"capacity_t": "26,5", "is_active": "0"}, trailer.pk)
        self.assertEqual(r.status_code, 200, r.content)
        trailer.refresh_from_db()
        self.assertEqual((float(trailer.capacity_t), trailer.is_active), (26.5, False))
        entries = AuditEntry.objects.filter(action="changed", object_id=str(trailer.pk), company=self.zl)
        self.assertTrue(entries.filter(message__contains="Виведено з експлуатації").exists())
        self.assertTrue(Trailer.objects.filter(pk=trailer.pk).exists())  # не видалено

    def test_driver_create_and_update(self):
        self.login(ZL)
        r = self.post("drivers-create", DRIVER)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["license_categories"], "B, C, CE")
        r = self.post("drivers-update", {"license_categories": "Z"}, r.json()["id"])
        self.assertIn("license_categories", r.json()["errors"])

    # --- Виведення з роботи закриває прив'язки (рішення 28.12.2026, п. 10) ---

    def _free_tractor(self):
        """Тягач ЗЛ без незавершених рейсів, з водієм і причепом, прив'язаними досі."""
        self.login(ZL)
        tractor = Tractor.objects.get(pk=self.post("tractors-create", TRACTOR).json()["id"])
        driver = Driver.objects.get(pk=self.post("drivers-create", DRIVER).json()["id"])
        trailer = Trailer.objects.filter(carrier=self.zl, is_active=True).first()
        Trip.objects.filter(trailer=trailer).update(status=Trip.Status.DELIVERED)
        today = datetime.date.today()
        past = today - datetime.timedelta(days=10)
        da = DriverAssignment.objects.create(tractor=tractor, driver=driver, date_from=past)
        tc = TrailerCoupling.objects.create(tractor=tractor, trailer=trailer, date_from=past)
        return tractor, driver, trailer, da, tc

    def test_retire_tractor_closes_open_links_today(self):
        tractor, driver, trailer, da, tc = self._free_tractor()
        future = DriverAssignment.objects.create(
            tractor=tractor, driver=driver, date_from=datetime.date.today() + datetime.timedelta(days=30))
        r = self.post("tractors-update", {"is_active": "0"}, tractor.pk)
        self.assertEqual(r.status_code, 200, r.content)
        da.refresh_from_db()
        tc.refresh_from_db()
        self.assertEqual((da.date_to, tc.date_to), (datetime.date.today(), datetime.date.today()))
        self.assertFalse(DriverAssignment.objects.filter(pk=future.pk).exists())
        entry = AuditEntry.objects.filter(object_id=str(tractor.pk), company=self.zl).latest("id")
        self.assertIn("прив'язки", entry.message)
        self.assertIn("закрито", entry.message)

    def test_retire_driver_and_trailer_close_their_links(self):
        tractor, driver, trailer, da, tc = self._free_tractor()
        self.assertEqual(self.post("drivers-update", {"is_active": "0"}, driver.pk).status_code, 200)
        self.assertEqual(self.post("trailers-update", {"is_active": "0"}, trailer.pk).status_code, 200)
        da.refresh_from_db()
        tc.refresh_from_db()
        self.assertEqual((da.date_to, tc.date_to), (datetime.date.today(), datetime.date.today()))
        # повторне збереження вже виведеного — без нових записів про прив'язки
        before = AuditEntry.objects.latest("id").pk
        self.post("drivers-update", {"phone": "+380670002222"}, driver.pk)
        self.assertFalse(AuditEntry.objects.filter(pk__gt=before, message__contains="прив'язки").exists())

    def test_cannot_retire_with_unfinished_trips(self):
        trip = Trip.objects.filter(allocation__carrier=self.zl).first()
        Trip.objects.filter(pk=trip.pk).update(status=Trip.Status.PLANNED, date=datetime.date.today())
        open_links = DriverAssignment.objects.filter(tractor=trip.tractor, date_to__isnull=True).count()
        self.login(ZL)
        r = self.post("tractors-update", {"is_active": "0"}, trip.tractor_id)
        self.assertEqual(r.status_code, 400)
        self.assertIn(trip.ttn_number, r.json()["detail"])
        trip.tractor.refresh_from_db()
        self.assertTrue(trip.tractor.is_active)
        self.assertEqual(DriverAssignment.objects.filter(tractor=trip.tractor, date_to__isnull=True).count(), open_links)
        # водій у дорозі з учорашнім рейсом — теж зайнятий
        Trip.objects.filter(pk=trip.pk).update(
            status=Trip.Status.IN_TRANSIT, date=datetime.date.today() - datetime.timedelta(days=1))
        r = self.post("drivers-update", {"is_active": "0"}, trip.driver_id)
        self.assertEqual(r.status_code, 400)
        self.assertIn(trip.ttn_number, r.json()["detail"])

    # --- Прив'язки ---

    def test_assign_new_driver_closes_previous(self):
        self.login(ZL)
        driver = Driver.objects.get(pk=self.post("drivers-create", DRIVER).json()["id"])
        tractor = Tractor.objects.filter(carrier=self.zl, is_active=True).first()
        day = datetime.date.today() + datetime.timedelta(days=400)
        r = self.post("driver-assignments-create", {"tractor": tractor.pk, "driver": driver.pk, "date_from": day.isoformat()})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(tractor.driver_on(day), driver)
        self.assertFalse(DriverAssignment.objects.filter(tractor=tractor, date_to__isnull=True).exclude(driver=driver).exists())
        # закрити прив'язку датою «по»
        r = self.post("driver-assignments-update", {"date_to": (day + datetime.timedelta(days=5)).isoformat()}, r.json()["id"])
        self.assertEqual(r.status_code, 200, r.content)

    def test_link_rules_from_model(self):
        self.login(ZL)
        tractor = Tractor.objects.filter(carrier=self.zl).first()
        no_ce = Driver.objects.get(pk=self.post("drivers-create", {**DRIVER, "license_categories": "B, C"}).json()["id"])
        r = self.post("driver-assignments-create", {"tractor": tractor.pk, "driver": no_ce.pk, "date_from": "2027-01-01"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("CE", r.json()["detail"])
        r = self.post("driver-assignments-create", {"tractor": tractor.pk, "driver": no_ce.pk, "date_from": "2027-01-01", "date_to": "2026-01-01"})
        self.assertEqual(r.status_code, 400)

    def test_cannot_link_foreign_vehicle(self):
        tractor = Tractor.objects.filter(carrier=self.zl).first()
        foreign = Trailer.objects.filter(carrier=self.dk).first()
        self.login(ZL)
        r = self.post("trailer-couplings-create", {"tractor": tractor.pk, "trailer": foreign.pk, "date_from": "2027-01-01"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("trailer", r.json()["errors"])
        coupling = TrailerCoupling.objects.filter(tractor__carrier=self.zl).first()
        self.login(DK)
        self.assertEqual(self.post("trailer-couplings-update", {"note": "x"}, coupling.pk).status_code, 404)

    # --- Точки ---

    def test_shipper_adds_point(self):
        self.login(NYVA)
        r = self.post("point-create", point_payload(i_own=True))
        self.assertEqual(r.status_code, 201, r.content)
        p = Point.objects.get(pk=r.json()["id"])
        self.assertEqual((p.company, p.added_by), (self.nyva, self.nyva))
        self.assertEqual(p.address, "вул. Садова, 3, с. Мачухи, Полтавський р-н, Полтавська обл.")
        self.assertTrue(AuditEntry.objects.filter(action="created", company=self.nyva, object_id=str(p.pk)).exists())

    def test_point_rules(self):
        self.login(NYVA)
        r = self.post("point-create", {**POINT, "use": "unloading", "lat": "60"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("lat", r.json()["errors"])
        self.assertIn("settlement", r.json()["errors"])
        self.login(AGRO)
        self.assertEqual(self.post("point-create", point_payload()).status_code, 403)

    def test_point_edit_own_only(self):
        point = Point.objects.filter(company=self.nyva).first()
        self.login(TERMINAL)
        self.assertEqual(self.post("point-update", {"hours": "цілодобово"}, point.pk).status_code, 404)
        self.login(NYVA)
        r = self.post("point-update", {"entrance_note": "Ворота 2", "lat": "49.123456", "lng": "34.654321"},
                      point.pk)
        self.assertEqual(r.status_code, 200, r.content)
        point.refresh_from_db()
        self.assertEqual(point.entrance_note, "Ворота 2")

    # --- Реквізити ---

    def test_company_details_and_rename_logged(self):
        self.login(ZL)
        r = self.post("company-update", {
            "phone": "+380441234567", "iban": self.zl.iban[:4] + " " + self.zl.iban[4:], "name": "Зерно-Логістик Плюс",
            "code": "11111111",
        }, self.zl.pk)
        self.assertEqual(r.status_code, 200, r.content)
        self.zl.refresh_from_db()
        self.assertEqual((self.zl.phone, self.zl.code), ("+380441234567", "99000109"))
        self.assertTrue(AuditEntry.objects.filter(action="company_renamed", company=self.zl).exists())
        self.assertIn("телефон", AuditEntry.objects.filter(action="company_changed", company=self.zl).latest("id").message)

    def test_company_validation_and_access(self):
        self.login(ZL)
        r = self.post("company-update", {"iban": "UA00123", "is_vat_payer": "1", "vat_number": ""}, self.zl.pk)
        self.assertEqual(r.status_code, 400)
        self.assertIn("iban", r.json()["errors"])
        r = self.post("company-update", {"is_vat_payer": "1", "vat_number": ""}, self.zl.pk)
        self.assertIn("vat_number", r.json()["errors"])
        self.assertEqual(self.post("company-update", {"phone": "1"}, self.dk.pk).status_code, 404)
