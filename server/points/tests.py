import json
import re
import shutil
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from companies.models import Company

from . import katottg, services
from .models import (
    Point,
    PointClaim,
    PointCorrection,
    PointLink,
    Territory,
    distance_m,
    find_duplicates,
    schedule_text,
    validate_schedule,
)


def company(code, **roles):
    return Company.objects.create(legal_form="ТОВ", name=f"К{code}", code=code,
                                  legal_address="м. Київ", **roles)


def territory(code):
    return Territory.objects.get(code=code)


def point(owner, use=Point.Use.LOADING, lat="49.600000", lng="34.500000", **kw):
    data = dict(company=owner, added_by=owner, name="Елеватор", kind=Point.Kind.ELEVATOR, use=use,
                settlement=territory("DEMO53010101"), street="вул. Заводська", building="12",
                lat=Decimal(lat), lng=Decimal(lng), hours="Цілодобово",
                contact_name="Диспетчер", contact_phone="+380660000000")
    data.update(kw)
    return Point(**data)


class TerritoryTests(TestCase):
    """Демо-набір КАТОТТГ створює міграція (0003): він є і в тестовій базі."""

    def test_demo_set_loaded_and_marked(self):
        self.assertTrue(Territory.objects.filter(is_demo=True).count() >= 40)
        self.assertFalse(Territory.objects.filter(is_demo=False).exists())
        for name in ("Полтавська", "Одеська", "Дніпропетровська", "Київська"):
            self.assertTrue(Territory.objects.filter(category="O", name=name).exists(), name)

    def test_labels_and_hierarchy(self):
        machukhy = territory("DEMO53010201")
        self.assertEqual(machukhy.label, "с. Мачухи")
        self.assertEqual(machukhy.oblast.name, "Полтавська")
        self.assertEqual(machukhy.full_label, "с. Мачухи, Полтавський р-н, Полтавська обл.")
        self.assertEqual([t.level for t in machukhy.ancestors()], [1, 2, 3, 4])
        self.assertEqual(territory("DEMO80").full_label, "м. Київ")
        self.assertTrue(territory("DEMO80").is_settlement)
        self.assertFalse(territory("DEMO530102").is_settlement)  # громада

    def test_load_demo_is_idempotent(self):
        n = Territory.objects.count()
        katottg.load_demo(Territory)
        self.assertEqual(Territory.objects.count(), n)


class ImportKatottgTests(TestCase):
    HEADER = ["Перший рівень", "Другий рівень", "Третій рівень", "Четвертий рівень", "Додатковий рівень",
              "Категорія об’єкта", "Назва об’єкта"]
    ROWS = [
        ["UA53000000000000001", "", "", "", "", "О", "Полтавська"],
        ["UA53000000000000001", "UA53080000000000002", "", "", "", "Р", "Полтавський"],
        ["UA53000000000000001", "UA53080000000000002", "UA53080370000000003", "", "", "Н", "Мачухівська"],
        ["UA53000000000000001", "UA53080000000000002", "UA53080370000000003", "UA53080370010000004", "",
         "С", "Мачухи"],
        ["UA80000000000000005", "", "", "", "", "К", "Київ"],
        ["UA80000000000000005", "", "", "", "UA80000000000000006", "В", "Дарницький"],
        ["", "", "", "", "", "", ""],
        ["зламаний рядок", "", "", "", "", "С", "Ніде"],
    ]

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write_csv(self, delimiter=";", encoding="utf-8-sig"):
        path = self.dir / "kodyfikator.csv"
        lines = ["Кодифікатор адміністративно-територіальних одиниць", ""]
        lines += [delimiter.join(r) for r in [self.HEADER, *self.ROWS]]
        path.write_text("\n".join(lines), encoding=encoding)
        return path

    def write_xlsx(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["Кодифікатор"])
        ws.append(self.HEADER)
        for r in self.ROWS:
            ws.append(r)
        path = self.dir / "kodyfikator.xlsx"
        wb.save(path)
        return path

    def test_read_official_csv(self):
        rows = list(katottg.read_official(self.write_csv()))
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[3], ("UA53080370010000004", "Мачухи", "C", "UA53080370000000003"))
        self.assertEqual(rows[5][2:], ("B", "UA80000000000000005"))
        self.assertEqual(len(list(katottg.read_official(self.write_csv(",", "cp1251")))), 6)

    def test_settlement_for_demo_ignores_apostrophe_style(self):
        """Демо «Кам'янське» (') знаходить офіційне «Кам’янське» (’) і не створює демо-набір наново."""
        demo_before = Territory.objects.filter(is_demo=True).count()
        katottg.import_official(Territory, [
            ("UA12000000000090473", "Дніпропетровська", "O", None),
            ("UA12040000000032213", "Кам’янський", "P", "UA12000000000090473"),
            ("UA12040150000015189", "Кам’янська", "H", "UA12040000000032213"),
            ("UA12040150010035377", "Кам’янське", "M", "UA12040150000015189"),
        ])
        t = katottg.settlement_for_demo(Territory, "DEMO12030101")
        self.assertEqual(t.code, "UA12040150010035377")
        self.assertEqual(Territory.objects.filter(is_demo=True).count(), demo_before)

    def test_read_official_latin_categories(self):
        """Файл від 07.07.2026 пише категорії латиницею (O, P, H, C) — ті самі записи."""
        cyr_to_lat = str.maketrans("ОРНСКВ", "OPHCKB")
        self.ROWS = [[*r[:5], r[5].translate(cyr_to_lat), r[6]] for r in type(self).ROWS]
        rows = list(katottg.read_official(self.write_csv()))
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[3], ("UA53080370010000004", "Мачухи", "C", "UA53080370000000003"))

    def test_import_xlsx_relinks_demo_points(self):
        owner = company("99990201", is_shipper=True)
        p = point(owner, settlement=territory("DEMO53010201"))
        p.full_clean()
        p.save()
        call_command("import_katottg", str(self.write_xlsx()), stdout=StringIO())
        real = Territory.objects.get(code="UA53080370010000004")
        self.assertFalse(real.is_demo)
        self.assertEqual(real.parent.parent.parent.name, "Полтавська")
        p.refresh_from_db()
        self.assertEqual(p.settlement, real)
        # невикористані демо-записи видалено, рівно як і демо-область Полтавщини
        self.assertFalse(Territory.objects.filter(is_demo=True).exists())
        # повторний імпорт нічого не дублює
        n = Territory.objects.count()
        call_command("import_katottg", str(self.write_xlsx()), stdout=StringIO())
        self.assertEqual(Territory.objects.count(), n)

    def test_keep_demo_and_bad_file(self):
        call_command("import_katottg", str(self.write_csv()), "--keep-demo", stdout=StringIO())
        self.assertTrue(Territory.objects.filter(is_demo=True).exists())
        bad = self.dir / "bad.csv"
        bad.write_text("a;b\n1;2\n", encoding="utf-8")
        with self.assertRaises(CommandError):
            call_command("import_katottg", str(bad), stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command("import_katottg", str(self.dir / "missing.xlsx"), stdout=StringIO())


class LegacyAddressTests(TestCase):
    def test_parse(self):
        self.assertEqual(katottg.parse_legacy_address("м. Полтава, вул. Заводська, 12"),
                         ("м.", "Полтава", "вул. Заводська", "12"))
        self.assertEqual(katottg.parse_legacy_address("Полтавська обл., с. Мачухи, тік №2")[:3],
                         ("с.", "Мачухи", ""))
        self.assertEqual(katottg.parse_legacy_address("десь у полі"), (None, None, "", ""))

    def test_match(self):
        self.assertEqual(katottg.match_settlement(Territory, "м. Кременчук, вул. Портова, 5").name, "Кременчук")
        self.assertEqual(katottg.match_settlement(Territory, "м. Київ, вул. Електродна, 4").code, "DEMO80")
        self.assertIsNone(katottg.match_settlement(Territory, "с. Мачухи"[:0] + "м. Мачухи"))  # не місто
        self.assertIsNone(katottg.match_settlement(Territory, "м. Харків"))  # немає в демо-наборі


class MigrationRuleTests(TestCase):
    """Правило переходу старих точок (міграція 0003) — та сама логіка на «живих» моделях."""

    def test_forwards_links_and_merges(self):
        from importlib import import_module

        from django.apps import apps

        migration = import_module("points.migrations.0003_shared_catalog_data")
        owner = company("99990301", is_shipper=True, is_consignee=True)
        other = company("99990302", is_shipper=True)
        base = dict(kind=Point.Kind.ELEVATOR, use=Point.Use.LOADING, hours="Цілодобово",
                    contact_name="Д", contact_phone="+380660000000")
        old = Point.objects.create(company=owner, name="Ворскла", address="м. Полтава, вул. Заводська, 12",
                                   lat=Decimal("49.610100"), lng=Decimal("34.586200"), **base)
        dup = Point.objects.create(company=other, name="ворскла ", address="м. Полтава, вул. Заводська, 12",
                                   lat=Decimal("49.610300"), lng=Decimal("34.586300"),
                                   **{**base, "use": Point.Use.UNLOADING})
        tik = Point.objects.create(company=other, name="Тік", address="Полтавська обл., с. Мачухи, тік №2",
                                   lat=Decimal("49.643100"), lng=Decimal("34.371200"), **base)
        nowhere = Point.objects.create(company=other, name="Поле", address="урочище Степ",
                                       lat=Decimal("48.0"), lng=Decimal("35.0"), **base)
        migration.forwards(apps, None)

        self.assertFalse(Point.objects.filter(pk=dup.pk).exists())
        old.refresh_from_db()
        self.assertEqual(old.use, Point.Use.BOTH)
        self.assertEqual((old.settlement.name, old.street, old.building), ("Полтава", "вул. Заводська", "12"))
        self.assertEqual(old.address, "вул. Заводська, 12, м. Полтава, Полтавський р-н, Полтавська обл.")
        self.assertIn("Злито дублікати", old.verification_note)
        self.assertEqual(set(old.links.values_list("company_id", flat=True)), {owner.id, other.id})
        self.assertEqual(old.added_by, owner)
        tik.refresh_from_db()
        self.assertEqual((tik.settlement.name, tik.street), ("Мачухи", "тік №2"))
        nowhere.refresh_from_db()
        self.assertIsNone(nowhere.settlement)
        self.assertEqual(nowhere.address, "урочище Степ")


class PointValidationTests(TestCase):
    def test_valid_point_composes_address(self):
        p = point(company("99990101", is_shipper=True))
        p.full_clean()
        self.assertEqual(p.address, "вул. Заводська, 12, м. Полтава, Полтавський р-н, Полтавська обл.")

    def test_owner_role_no_longer_limits_use(self):
        """Склад спільний: призначення не залежить від ролі компанії, що його внесла."""
        point(company("99990102", is_shipper=True), use=Point.Use.BOTH).full_clean()
        point(None, use=Point.Use.UNLOADING).full_clean()

    def test_settlement_must_be_settlement(self):
        with self.assertRaises(ValidationError) as e:
            point(None, settlement=territory("DEMO530102")).full_clean()
        self.assertIn("settlement", e.exception.message_dict)
        with self.assertRaises(ValidationError):
            point(None, settlement=None, address="").full_clean()

    def test_coordinates_inside_ukraine(self):
        owner = company("99990106", is_shipper=True)
        with self.assertRaises(ValidationError):
            point(owner, lat="34.500000", lng="49.600000").full_clean()  # переплутані місцями
        with self.assertRaises(ValidationError):
            point(owner, lat="55.750000", lng="37.610000").full_clean()  # поза межами

    def test_schedule(self):
        p = point(None, hours="", schedule={"mon": [["08:00", "12:00"], ["13:00", "20:00"]], "tue": []})
        p.full_clean()
        self.assertEqual(p.hours, "Пн 08:00–12:00, 13:00–20:00; Вт–Нд — вихідний")
        for bad in ({"xyz": []}, {"mon": [["20:00", "08:00"]]}, {"mon": [["8:00", "20:00"]]},
                    {"mon": [["08:00", "12:00"], ["11:00", "13:00"]]}, {"mon": "08-20"}):
            with self.assertRaises(ValidationError, msg=bad):
                validate_schedule(bad)
        with self.assertRaises(ValidationError):
            point(None, hours="", schedule={}).full_clean()  # ні графіка, ні годин

    def test_schedule_text(self):
        h24 = {d: [["00:00", "24:00"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
        self.assertEqual(schedule_text(h24), "Цілодобово")
        week = {**{d: [["08:00", "20:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}, "sat": [["08:00", "14:00"]]}
        self.assertEqual(schedule_text(week), "Пн–Пт 08:00–20:00; Сб 08:00–14:00; Нд — вихідний")

    def test_throughput_limits(self):
        # два потоки черги: машин на годину — у потоці черги точки (queues.PointQueueSettings)
        from queues.models import PointQueueSettings

        p = point(None)
        with self.assertRaises(ValidationError):
            PointQueueSettings(point=p, side="loading", throughput_per_hour=0).full_clean(exclude=["point"])
        PointQueueSettings(point=p, side="loading", throughput_per_hour=6,
                           queue_mode=Point.QueueMode.SLOTS).full_clean(exclude=["point"])

    def test_google_maps_url(self):
        p = point(None, lat="49.610100", lng="34.586200")
        self.assertEqual(p.google_maps_url, "https://www.google.com/maps/search/?api=1&query=49.610100,34.586200")

    def test_can_edit(self):
        a, b = company("99990107", is_shipper=True), company("99990108", is_shipper=True)
        p = point(a)
        self.assertTrue(p.can_edit({a.id}))
        self.assertFalse(p.can_edit({b.id}))
        orphan = point(None, added_by=b)
        self.assertTrue(orphan.can_edit({b.id}))
        orphan.verification = Point.Verification.VERIFIED
        self.assertFalse(orphan.can_edit({b.id}))  # перевірену без власника змінює лише оператор


class DuplicateTests(TestCase):
    def setUp(self):
        self.p = point(company("99990401", is_shipper=True))
        self.p.full_clean()
        self.p.save()

    def test_same_address_normalized(self):
        found = find_duplicates(settlement_id=self.p.settlement_id, street="Заводська вулиця", building="12",
                                lat=None, lng=None)
        self.assertEqual(found, [(self.p, "address")])
        self.assertEqual(find_duplicates(settlement_id=self.p.settlement_id, street="вул. Заводська",
                                         building="14", lat=None, lng=None), [])

    def test_near_by_distance(self):
        # ~150 м на північ
        found = find_duplicates(settlement_id=None, street="", building="", lat=Decimal("49.601350"),
                                lng=Decimal("34.500000"))
        self.assertEqual(found, [(self.p, "near")])
        self.assertEqual(find_duplicates(settlement_id=None, street="", building="", lat=Decimal("49.610000"),
                                         lng=Decimal("34.500000")), [])
        with override_settings(POINT_DUPLICATE_RADIUS_M=50):
            self.assertEqual(find_duplicates(settlement_id=None, street="", building="",
                                             lat=Decimal("49.601350"), lng=Decimal("34.500000")), [])
        self.assertEqual(find_duplicates(settlement_id=None, street="", building="", lat=self.p.lat,
                                         lng=self.p.lng, exclude_pk=self.p.pk), [])

    def test_distance(self):
        self.assertAlmostEqual(distance_m(50.4501, 30.5234, 49.8397, 24.0297) / 1000, 468, delta=3)


class ServicesTests(TestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_superuser("op@test.example", "s3cret-pass")
        self.a = company("99990501", is_shipper=True)
        self.b = company("99990502", is_consignee=True)
        self.p = point(None, added_by=self.a)
        self.p.full_clean()
        self.p.save()

    def test_approve_claim_sets_owner_and_rejects_others(self):
        claim = PointClaim.objects.create(point=self.p, company=self.b)
        other = PointClaim.objects.create(point=self.p, company=self.a)
        services.approve_claim(claim, self.operator, "Договір оренди перевірено")
        self.p.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.p.company, self.b)
        self.assertEqual(other.status, PointClaim.Status.REJECTED)
        self.assertTrue(PointLink.objects.filter(point=self.p, company=self.b, source="owner").exists())
        with self.assertRaises(ValidationError):
            services.approve_claim(claim, self.operator)

    def test_one_pending_claim_per_company(self):
        from django.db import IntegrityError, transaction
        PointClaim.objects.create(point=self.p, company=self.b)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PointClaim.objects.create(point=self.p, company=self.b)

    def test_verify_and_unverify(self):
        services.verify(self.p, self.operator)
        self.p.refresh_from_db()
        self.assertTrue(self.p.is_verified)
        self.assertEqual(self.p.verified_by, self.operator)
        services.unverify(self.p, reason="адресу змінено")
        self.assertFalse(self.p.is_verified)
        self.assertIsNone(self.p.verified_at)

    def test_resolve_correction(self):
        c = PointCorrection.objects.create(point=self.p, company=self.b, text="Не той телефон")
        with self.assertRaises(ValidationError):
            services.resolve_correction(c, self.operator, "open")
        services.resolve_correction(c, self.operator, "accepted", "Дякуємо")
        self.assertEqual(c.status, "accepted")
        with self.assertRaises(ValidationError):
            services.resolve_correction(c, self.operator, "rejected")


class PointAdminTests(TestCase):
    def setUp(self):
        call_command("load_demo_points", stdout=StringIO())
        admin = get_user_model().objects.create_superuser("admin@test.example", "s3cret-pass")
        self.client.force_login(admin)

    def test_demo_points(self):
        self.assertEqual(Point.objects.count(), 6)
        self.assertEqual(Point.objects.filter(use__in=["unloading", "both"]).count(), 5)
        self.assertFalse(Point.objects.filter(settlement__isnull=True).exists())
        self.assertTrue(Point.objects.filter(verification="verified").exists())
        self.assertTrue(Point.objects.filter(verification="unverified").exists())
        self.assertTrue(all(p.links.filter(company=p.company).exists() for p in Point.objects.all()))
        self.assertTrue(all(f.throughput_per_hour for p in Point.objects.all() for f in p.queue_flows.all()))
        self.assertEqual(sum(p.queue_flows.count() for p in Point.objects.all()), 12)  # по два потоки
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

    def test_other_admin_pages(self):
        p = Point.objects.first()
        PointClaim.objects.create(point=p, company=Company.objects.get(code="99000101"))
        PointCorrection.objects.create(point=p, company=Company.objects.get(code="99000101"), text="Інший телефон")
        for url in ["/admin/points/pointclaim/", "/admin/points/pointcorrection/", "/admin/points/territory/",
                    "/admin/points/territory/?q=Мачухи"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_admin_actions(self):
        p = Point.objects.filter(verification="unverified").first()
        r = self.client.post("/admin/points/point/", {"action": "mark_verified", "_selected_action": [p.pk]})
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertTrue(p.is_verified)
        claim = PointClaim.objects.create(point=p, company=Company.objects.get(code="99000101"))
        self.client.post("/admin/points/pointclaim/", {"action": "approve", "_selected_action": [claim.pk]})
        p.refresh_from_db()
        self.assertEqual(p.company.code, "99000101")


class OrderLinksTests(TestCase):
    def test_order_links_parties_to_points(self):
        call_command("load_demo_orders", stdout=StringIO())
        from orders.models import Order
        o = Order.objects.select_related("loading_point").first()
        self.assertTrue(PointLink.objects.filter(point=o.loading_point, company=o.shipper).exists())
        self.assertTrue(PointLink.objects.filter(point=o.unloading_point, company=o.consignee).exists())
        self.assertTrue(PointLink.objects.filter(point=o.loading_point, company=o.customer, source="order").exists()
                        or o.customer_id == o.loading_point.company_id)
