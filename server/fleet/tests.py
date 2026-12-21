import datetime
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from companies.models import Company

from .models import Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling
from .validators import normalize_plate

D = datetime.date


def carrier(code="99990001", name="Перевізник"):
    return Company.objects.create(
        legal_form="ТОВ", name=name, code=code, legal_address="м. Київ", is_carrier=True
    )


def tractor(company, plate="ВН 0001 АА", vin="WMA06XZZ7KM000001"):
    t = Tractor(carrier=company, make_model="MAN TGX", plate=plate, vin=vin, reg_cert_number="САА 1")
    t.full_clean()
    t.save()
    return t


def trailer(company, plate="ВН 0002 ХО", body="grain"):
    t = Trailer(carrier=company, make_model="Wielton", plate=plate, body=body, capacity_t=25,
                reg_cert_number="САА 2")
    t.full_clean()
    t.save()
    return t


def driver(company, lic="ВХК 000001", cats="C, CE", valid=D(2030, 1, 1), last="Іваненко"):
    dr = Driver(carrier=company, last_name=last, first_name="Іван", phone="+380670000000",
                license_number=lic, license_categories=cats, license_valid_to=valid)
    dr.full_clean()
    dr.save()
    return dr


def assign(t, dr, start, end=None):
    a = DriverAssignment(tractor=t, driver=dr, date_from=start, date_to=end)
    a.full_clean()
    a.save()
    return a


class VehicleTests(TestCase):
    def test_plate_normalized_cyrillic_and_latin_equal(self):
        self.assertEqual(normalize_plate("вн 2731 ек"), "BH2731EK")
        self.assertEqual(normalize_plate("BH-2731-EK"), "BH2731EK")
        c = carrier()
        tractor(c, plate="ВН 2731 ЕК")
        with self.assertRaises(ValidationError):
            tractor(c, plate="BH2731EK", vin="WMA06XZZ7KM000002")  # той самий номер латиницею

    def test_vin_checked(self):
        c = carrier()
        with self.assertRaises(ValidationError):
            tractor(c, vin="WMA06XZZ7KM00000O")  # літера O заборонена

    def test_leasing_needs_contract(self):
        c = carrier()
        t = Tractor(carrier=c, make_model="DAF", plate="AA0001AA", vin="XLRTEH4300G000001",
                    reg_cert_number="САА 3", ownership="leasing")
        with self.assertRaises(ValidationError):
            t.full_clean()
        t.ownership_doc = "Договір лізингу № 1"
        t.full_clean()

    def test_carrier_must_have_carrier_role(self):
        shipper = Company.objects.create(legal_form="ТОВ", name="Склад", code="99990009",
                                         legal_address="м. Київ", is_shipper=True)
        t = Tractor(carrier=shipper, make_model="MAN", plate="AA0002AA", vin="WMA06XZZ7KM000009",
                    reg_cert_number="САА 4")
        with self.assertRaises(ValidationError):
            t.full_clean()

    def test_driver_categories(self):
        c = carrier()
        dr = driver(c, cats="b,c ce")
        self.assertEqual(dr.license_categories, "B, C, CE")
        with self.assertRaises(ValidationError):
            driver(c, lic="ВХК 000002", cats="C, XX")


class AssignmentTests(TestCase):
    def setUp(self):
        self.c = carrier()
        self.t1 = tractor(self.c)
        self.t2 = tractor(self.c, plate="ВН 0003 АА", vin="WMA06XZZ7KM000003")
        self.ivan = driver(self.c)
        self.petro = driver(self.c, lic="ВХК 000004", last="Петренко")

    def test_new_driver_from_date_closes_previous(self):
        assign(self.t1, self.ivan, D(2026, 9, 1))
        assign(self.t1, self.petro, D(2026, 12, 1))
        first = DriverAssignment.objects.get(driver=self.ivan)
        self.assertEqual(first.date_to, D(2026, 11, 30))
        self.assertEqual(self.t1.driver_on(D(2026, 11, 30)), self.ivan)
        self.assertEqual(self.t1.driver_on(D(2026, 12, 1)), self.petro)
        self.assertIsNone(self.t1.driver_on(D(2026, 8, 31)))

    def test_driver_moving_to_other_tractor_leaves_first(self):
        assign(self.t1, self.ivan, D(2026, 9, 1))
        assign(self.t2, self.ivan, D(2026, 12, 1))
        self.assertEqual(self.t1.driver_on(D(2026, 11, 30)), self.ivan)
        self.assertIsNone(self.t1.driver_on(D(2026, 12, 1)))
        self.assertEqual(self.t2.driver_on(D(2026, 12, 1)), self.ivan)

    def test_overlapping_closed_periods_rejected(self):
        assign(self.t1, self.ivan, D(2026, 9, 1), D(2026, 9, 30))
        with self.assertRaises(ValidationError):
            assign(self.t1, self.petro, D(2026, 9, 15), D(2026, 10, 15))
        assign(self.t1, self.petro, D(2026, 10, 1), D(2026, 10, 15))  # стик у стик — можна

    def test_same_start_as_open_rejected(self):
        assign(self.t1, self.ivan, D(2026, 9, 1))
        with self.assertRaises(ValidationError):
            assign(self.t1, self.petro, D(2026, 9, 1))

    def test_dates_order(self):
        with self.assertRaises(ValidationError):
            assign(self.t1, self.ivan, D(2026, 9, 10), D(2026, 9, 1))

    def test_no_subcontractor_driver(self):
        other = carrier(code="99990002", name="Інший")
        stranger = driver(other, lic="ВХК 000005")
        with self.assertRaises(ValidationError):
            assign(self.t1, stranger, D(2026, 9, 1))

    def test_driver_needs_ce_and_valid_license(self):
        no_ce = driver(self.c, lic="ВХК 000006", cats="B, C")
        with self.assertRaises(ValidationError):
            assign(self.t1, no_ce, D(2026, 9, 1))
        expired = driver(self.c, lic="ВХК 000007", valid=D(2026, 6, 1))
        with self.assertRaises(ValidationError):
            assign(self.t1, expired, D(2026, 9, 1))


class CouplingTests(TestCase):
    def test_tent_then_grain(self):
        c = carrier()
        t = tractor(c)
        tent = trailer(c, plate="ВН 0010 ХМ", body="tent")
        grain = trailer(c, plate="ВН 0011 ХО")
        for tr, start in [(tent, D(2026, 11, 1)), (grain, D(2026, 12, 1))]:
            cp = TrailerCoupling(tractor=t, trailer=tr, date_from=start)
            cp.full_clean()
            cp.save()
        self.assertEqual(t.trailer_on(D(2026, 11, 15)), tent)
        self.assertEqual(t.trailer_on(D(2026, 12, 15)), grain)

    def test_trailer_of_other_carrier_rejected(self):
        t = tractor(carrier())
        foreign = trailer(carrier(code="99990003", name="Чужий"))
        with self.assertRaises(ValidationError):
            TrailerCoupling(tractor=t, trailer=foreign, date_from=D(2026, 9, 1)).full_clean()


class AdminPagesTests(TestCase):
    def test_fleet_admin_pages_open(self):
        from django.contrib.auth import get_user_model

        call_command("load_demo_fleet", stdout=StringIO())
        admin = get_user_model().objects.create_superuser("admin@test.example", "s3cret-pass")
        self.client.force_login(admin)
        t = Tractor.objects.get(plate="BH2731EK")
        dr = Driver.objects.first()
        tr = Trailer.objects.first()
        urls = [
            "/admin/", "/admin/fleet/tractor/", f"/admin/fleet/tractor/{t.pk}/change/",
            "/admin/fleet/tractor/add/", "/admin/fleet/trailer/", f"/admin/fleet/trailer/{tr.pk}/change/",
            "/admin/fleet/driver/", f"/admin/fleet/driver/{dr.pk}/change/",
            "/admin/fleet/driverassignment/", "/admin/fleet/trailercoupling/",
            "/admin/companies/company/", "/admin/accounts/user/",
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        page = self.client.get(f"/admin/fleet/tractor/{t.pk}/change/").content.decode()
        self.assertIn("Мартинюк", page)


class DemoFleetTests(TestCase):
    def test_load_demo_fleet_twice(self):
        out = StringIO()
        call_command("load_demo_fleet", stdout=out)
        call_command("load_demo_fleet", stdout=out)
        self.assertEqual(Tractor.objects.count(), 7)
        self.assertEqual(Trailer.objects.count(), 9)
        self.assertEqual(Driver.objects.count(), 8)
        t = Tractor.objects.get(plate="BH2731EK")
        self.assertEqual(t.trailer_on(D(2026, 11, 15)).body, "tent")
        self.assertEqual(t.trailer_on(D(2026, 12, 20)).body, "grain")
        self.assertEqual(t.driver_on(D(2026, 11, 15)).last_name, "Гнатюк")
        self.assertEqual(t.driver_on(D(2026, 12, 20)).last_name, "Мартинюк")
