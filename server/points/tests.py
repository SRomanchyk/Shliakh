import json
import re
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from companies.models import Company

from .models import Point


def company(code, **roles):
    return Company.objects.create(legal_form="ТОВ", name=f"К{code}", code=code,
                                  legal_address="м. Київ", **roles)


def point(owner, use=Point.Use.LOADING, lat="49.600000", lng="34.500000"):
    return Point(company=owner, name="Елеватор", kind=Point.Kind.ELEVATOR, use=use,
                 address="м. Полтава", lat=Decimal(lat), lng=Decimal(lng), hours="Цілодобово",
                 contact_name="Диспетчер", contact_phone="+380660000000")


class PointValidationTests(TestCase):
    def test_loading_point_of_shipper(self):
        point(company("99990101", is_shipper=True)).full_clean()

    def test_use_must_match_company_role(self):
        shipper = company("99990102", is_shipper=True)
        consignee = company("99990103", is_consignee=True)
        with self.assertRaises(ValidationError):
            point(shipper, use=Point.Use.UNLOADING).full_clean()
        with self.assertRaises(ValidationError):
            point(consignee, use=Point.Use.LOADING).full_clean()
        with self.assertRaises(ValidationError):
            point(shipper, use=Point.Use.BOTH).full_clean()
        both = company("99990104", is_shipper=True, is_consignee=True)
        point(both, use=Point.Use.BOTH).full_clean()

    def test_customer_who_is_also_shipper(self):
        point(company("99990105", is_customer=True, is_shipper=True)).full_clean()

    def test_coordinates_inside_ukraine(self):
        owner = company("99990106", is_shipper=True)
        with self.assertRaises(ValidationError):
            point(owner, lat="34.500000", lng="49.600000").full_clean()  # переплутані місцями
        with self.assertRaises(ValidationError):
            point(owner, lat="55.750000", lng="37.610000").full_clean()  # поза межами


class PointAdminTests(TestCase):
    def setUp(self):
        call_command("load_demo_points", stdout=StringIO())
        admin = get_user_model().objects.create_superuser("admin@test.example", "s3cret-pass")
        self.client.force_login(admin)

    def test_demo_points(self):
        self.assertEqual(Point.objects.count(), 6)
        self.assertEqual(Point.objects.filter(use__in=["unloading", "both"]).count(), 5)
        call_command("load_demo_points", stdout=StringIO())
        self.assertEqual(Point.objects.count(), 6)

    def test_list_page_has_map_data(self):
        response = self.client.get("/admin/points/point/")
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        self.assertIn('id="point-list-map"', page)
        match = re.search(r'<script id="points-data"[^>]*>(.*?)</script>', page, re.S)
        self.assertIsNotNone(match)
        data = json.loads(match.group(1))
        self.assertEqual(len(data), 6)
        self.assertTrue(all(44 < p["lat"] < 53 for p in data))

    def test_change_and_add_pages_have_map(self):
        p = Point.objects.first()
        for url in [f"/admin/points/point/{p.pk}/change/", "/admin/points/point/add/"]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertIn('id="point-edit-map"', response.content.decode())
