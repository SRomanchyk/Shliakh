"""Спільний довідник точок у кабінеті (хвиля Д-1)."""

import io
import json
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from companies.models import Company
from points.models import Point, PointClaim, PointCorrection, PointLink, Territory

NYVA = "agronom@nyva.example"        # відправник, власник току в Мачухах
TERMINAL = "terminal@chzt.example"   # одержувач, власник терміналу в Чорноморську
AGRO = "logist@agro-shid.example"    # лише замовник
ZL = "dispatch@zernolog.example"     # перевізник
TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-points-")
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class SharedCatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_points", stdout=io.StringIO())
        cls.nyva = Company.objects.get(code="99000102")
        cls.terminal = Company.objects.get(code="99000105")
        cls.tik = Point.objects.get(name__startswith="Тік")
        cls.port = Point.objects.get(name__startswith="Зерновий термінал")
        cls.poltava = Territory.objects.get(code="DEMO53010101")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, name, data=None, *args, **kw):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, **kw)

    def get(self, name, *args, **params):
        return self.client.get(reverse(f"api:{name}", args=args), params)

    def payload(self, **kw):
        return {
            "name": "Склад «Полтава-Агро»", "kind": "warehouse", "use": "both", "settlement": self.poltava.pk,
            "street": "вул. Ковпака", "building": "26", "lat": "49.570000", "lng": "34.550000",
            "contact_name": "Олег", "contact_phone": "+380501112233",
            "schedule": json.dumps({d: [["08:00", "18:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}),
            "throughput_per_hour": "5", "queue_mode": "live", "entrance_note": "В'їзд з боку траси",
            **kw,
        }

    # --- Перегляд ---

    def test_my_points_and_catalog(self):
        self.login(NYVA)
        mine = self.get("point-list").json()
        self.assertEqual([p["id"] for p in mine], [self.tik.id])
        self.assertTrue(mine[0]["is_owner"] and mine[0]["can_edit"])
        self.assertEqual(mine[0]["maps_url"], f"https://www.google.com/maps/search/?api=1&query={self.tik.lat},{self.tik.lng}")
        self.assertEqual(mine[0]["settlement_label"], "с. Мачухи, Полтавський р-н, Полтавська обл.")
        self.assertEqual(mine[0]["oblast"]["label"], "Полтавська обл.")
        self.assertEqual(mine[0]["flows"]["loading"]["throughput_per_hour"], 4)
        self.assertFalse(mine[0]["flows"]["unloading"]["enabled"])  # тік лише відвантажує
        data = self.get("point-catalog").json()
        self.assertEqual(data["count"], 6)
        port = next(p for p in data["results"] if p["id"] == self.port.id)
        self.assertFalse(port["is_mine"] or port["can_edit"])
        self.assertIsNone(port["has_title_doc_scan"])  # скан — лише власнику
        self.assertIn("verified", port)

    def test_catalog_filters(self):
        self.login(ZL)
        odesa = Territory.objects.get(code="DEMO51")
        r = self.get("point-catalog", oblast=odesa.pk).json()
        self.assertEqual({p["settlement_label"].split(",")[0] for p in r["results"]}, {"м. Чорноморськ", "м. Ізмаїл"})
        self.assertEqual(self.get("point-catalog", q="Мачухи").json()["count"], 1)
        self.assertEqual(self.get("point-catalog", use="loading").json()["count"], 4)  # + млин (відвантажує борошно, хвиля 4)
        verified = self.get("point-catalog", verified="1").json()
        self.assertTrue(all(p["verified"] for p in verified["results"]))
        kyiv = Territory.objects.get(code="DEMO80")
        self.assertEqual(self.get("point-catalog", oblast=kyiv.pk).json()["count"], 1)

    def test_contacts_hidden_from_not_accredited(self):
        Company.objects.filter(code="99000109").update(accreditation=Company.Accreditation.NONE)
        self.login(ZL)
        port = next(p for p in self.get("point-catalog").json()["results"] if p["id"] == self.port.id)
        self.assertEqual((port["contact_name"], port["contact_phone"]), ("", ""))

    def test_anonymous_has_no_access(self):
        for name in ("point-catalog", "territories", "point-duplicates"):
            self.assertIn(self.get(name).status_code, (401, 403), name)

    def test_territories(self):
        self.login(NYVA)
        oblasts = self.get("territories").json()
        self.assertIn("Полтавська обл.", [t["label"] for t in oblasts])
        poltavska = next(t for t in oblasts if t["name"] == "Полтавська" and t["category"] == "O")
        hromadas = self.get("territories", oblast=poltavska["id"]).json()
        machukhivska = next(t for t in hromadas if t["name"] == "Мачухівська")
        villages = self.get("territories", parent=machukhivska["id"]).json()
        self.assertIn("Мачухи", [t["name"] for t in villages])
        found = self.get("territories", q="Крем").json()
        self.assertEqual([t["full_label"] for t in found], ["м. Кременчук, Кременчуцький р-н, Полтавська обл."])
        self.assertTrue(found[0]["is_demo"])

    # --- Додати ---

    def test_add_point_not_owner_by_default(self):
        self.login(NYVA)
        r = self.post("point-create", self.payload())
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        p = Point.objects.get(pk=body["id"])
        self.assertIsNone(p.company)
        self.assertEqual((p.added_by, p.verification), (self.nyva, "unverified"))
        self.assertEqual(p.hours, "Пн–Пт 08:00–18:00; Сб–Нд — вихідний")
        # старі плоскі поля черги (без flows) — однаково в обидва потоки
        self.assertEqual({(f.side, f.throughput_per_hour, f.queue_mode) for f in p.queue_flows.all()},
                         {("loading", 5, "live"), ("unloading", 5, "live")})
        self.assertTrue(body["can_edit"] and not body["is_owner"])
        self.assertEqual(body["my_link"], "added")
        self.assertIn(p.id, [x["id"] for x in self.get("point-list").json()])

    def test_duplicate_same_address_blocked(self):
        self.login(TERMINAL)
        r = self.post("point-create", self.payload(name="Інша назва", street="вулиця Заводська", building="12",
                                                   lat="49.700000", lng="34.700000", confirm_new="1"))
        self.assertEqual(r.status_code, 409, r.content)
        body = r.json()
        self.assertFalse(body["can_confirm"])
        self.assertEqual(body["duplicates"][0]["name"], "Ворскла-Елеватор, Полтава")
        self.assertEqual(body["duplicates"][0]["reason"], "address")

    def test_duplicate_near_needs_confirmation(self):
        self.login(TERMINAL)
        near = self.payload(lat="49.611000", lng="34.586200")  # ~100 м від Ворскла-Елеватора
        r = self.post("point-create", near)
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()["can_confirm"])
        self.assertEqual(r.json()["duplicates"][0]["reason"], "near")
        r = self.post("point-create", {**near, "confirm_new": "true"})
        self.assertEqual(r.status_code, 201, r.content)
        # перевірка дублікатів без збереження
        d = self.get("point-duplicates", settlement=self.poltava.pk, street="Заводська", building="12").json()
        self.assertEqual([x["reason"] for x in d["duplicates"]][:1], ["address"])

    def test_add_own_warehouse_and_validation(self):
        self.login(NYVA)
        scan = SimpleUploadedFile("lease.png", PNG, content_type="image/png")
        r = self.post("point-create", self.payload(i_own="true", title_doc_kind="lease", title_doc_scan=scan))
        self.assertEqual(r.status_code, 201, r.content)
        p = Point.objects.get(pk=r.json()["id"])
        self.assertEqual(p.company, self.nyva)
        self.assertTrue(r.json()["has_title_doc_scan"])
        self.assertEqual(self.client.get(reverse("api:point-title-doc", args=[p.pk])).status_code, 200)
        self.login(TERMINAL)
        self.assertEqual(self.client.get(reverse("api:point-title-doc", args=[p.pk])).status_code, 404)
        self.login(NYVA)
        bad = self.post("point-create", self.payload(settlement=Territory.objects.get(code="DEMO530102").pk))
        self.assertEqual(bad.status_code, 400)
        self.assertIn("settlement", bad.json()["errors"])
        bad = self.post("point-create", self.payload(schedule="{not json", lat="48.5"))
        self.assertIn("schedule", bad.json()["errors"])
        self.login(ZL)  # перевізник складів не вносить
        self.assertEqual(self.post("point-create", self.payload()).status_code, 403)

    # --- Змінити ---

    def test_only_owner_edits(self):
        self.login(TERMINAL)
        self.assertEqual(self.post("point-update", {"name": "x"}, self.tik.pk).status_code, 404)  # не моя
        self.post("point-link", None, self.tik.pk)  # додали до своїх — бачимо, але не змінюємо
        r = self.post("point-update", {"name": "x"}, self.tik.pk)
        self.assertEqual(r.status_code, 403)
        self.assertIn("Запропонуйте", r.json()["detail"].replace("Натисніть «Запропонувати", "Запропонуйте"))
        self.login(NYVA)
        r = self.post("point-update", {"entrance_note": "Ворота 2", "company": self.terminal.pk}, self.tik.pk)
        self.assertEqual(r.status_code, 200, r.content)
        self.tik.refresh_from_db()
        self.assertEqual((self.tik.entrance_note, self.tik.company), ("Ворота 2", self.nyva))

    def test_address_change_drops_verification(self):
        Point.objects.filter(pk=self.tik.pk).update(verification="verified")
        self.login(NYVA)
        self.post("point-update", {"contact_name": "Новий"}, self.tik.pk)
        self.tik.refresh_from_db()
        self.assertTrue(self.tik.is_verified)  # контакт — не адреса
        r = self.post("point-update", {"lat": "49.650000"}, self.tik.pk)
        self.assertEqual(r.status_code, 200, r.content)
        self.tik.refresh_from_db()
        self.assertFalse(self.tik.is_verified)
        self.assertIn("перевірка", self.tik.verification_note)

    def test_link_and_unlink(self):
        self.login(TERMINAL)
        self.assertEqual(self.post("point-link", None, self.tik.pk).status_code, 200)
        self.assertEqual(PointLink.objects.get(point=self.tik, company=self.terminal).source, "manual")
        self.assertEqual(self.post("point-unlink", None, self.tik.pk).status_code, 200)
        self.assertFalse(PointLink.objects.filter(point=self.tik, company=self.terminal).exists())
        self.assertEqual(self.post("point-unlink", None, self.port.pk).status_code, 400)  # власник не прибирає

    # --- «Це мій склад» і виправлення ---

    def test_claim(self):
        self.login(TERMINAL)
        scan = SimpleUploadedFile("own.png", PNG, content_type="image/png")
        r = self.post("point-claim", {"title_doc_kind": "ownership", "title_doc_scan": scan, "note": "Ми власники"},
                      self.tik.pk)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.post("point-claim", {}, self.tik.pk).status_code, 400)  # уже подано
        claim = PointClaim.objects.get(point=self.tik, company=self.terminal)
        self.assertEqual(claim.status, "pending")
        mine = next(p for p in self.get("point-list").json() if p["id"] == self.tik.pk)
        self.assertEqual(mine["my_claim"]["status"], "pending")
        self.assertEqual(self.post("point-claim", {}, self.port.pk).status_code, 400)  # уже власник
        self.login(AGRO)  # замовник без ролі відправника/одержувача складів не заявляє
        self.assertEqual(self.post("point-claim", {}, self.tik.pk).status_code, 403)

    def test_suggest_correction(self):
        self.login(ZL)  # перевізник теж може підказати: водії бачать склад наживо
        self.assertEqual(self.post("point-suggest", {"text": "x"}, self.tik.pk).status_code, 400)
        r = self.post("point-suggest", {"text": "В'їзд перенесли на вул. Шкільну"}, self.tik.pk)
        self.assertEqual(r.status_code, 201, r.content)
        cid = r.json()["id"]
        self.assertEqual(len(self.get("point-corrections", self.tik.pk).json()), 1)  # своя
        self.login(TERMINAL)
        self.assertEqual(self.get("point-corrections", self.tik.pk).json(), [])  # чужі не бачить
        self.assertEqual(self.post("point-correction-resolve", {"status": "accepted"}, cid).status_code, 404)
        self.login(NYVA)
        mine = self.get("point-list").json()[0]
        self.assertEqual(mine["open_corrections"], 1)
        self.assertEqual(self.get("point-corrections", self.tik.pk).json()[0]["company_name"],
                         str(Company.objects.get(code="99000109")))
        r = self.post("point-correction-resolve", {"status": "accepted", "reply": "Виправили"}, cid)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(PointCorrection.objects.get(pk=cid).status, "accepted")

    # --- Форма замовлення ---

    def test_parties_use_links_and_catalog(self):
        self.login(AGRO)
        PointLink.ensure(self.port, self.nyva, PointLink.Source.MANUAL)  # не стосується вантажовідправника
        data = self.client.get(reverse("api:catalog-parties")).json()
        nyva = next(c for c in data["shippers"] if c["id"] == self.nyva.id)
        self.assertEqual([p["id"] for p in nyva["points"]], [self.tik.id])  # термінал — лише вивантаження
        self.assertEqual(len(data["loading_points"]), 4)  # + млин (хвиля 4)
        self.assertEqual(len(data["unloading_points"]), 5)
        self.assertIn("verified", data["loading_points"][0])
