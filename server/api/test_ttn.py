"""ТТН (хвиля 5): нумерація в серії відправника, код платформи, налаштування серії."""

import io

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from companies.models import Company, Membership
from orders.models import Counter, Order
from trips.models import Trip, TtnCounter, next_ttn_number

NYVA = "agronom@nyva.example"        # відправник рейсів замовлення 1042, адміністратор
AGRO = "logist@agro-shid.example"    # замовник


class TtnNumberingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.nyva = Company.objects.get(code="99000102")
        cls.khp = Company.objects.get(code="99000104")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def test_demo_trips_numbered_in_shipper_series(self):
        trip = Trip.objects.get(allocation__order__number=1042, seq=1)
        self.assertRegex(trip.ttn_number, r"^НП-\d{4}-\d{6}$")
        self.assertTrue(trip.platform_code.startswith("SHL-"))
        self.assertEqual(Trip.objects.filter(platform_code="").count(), 0)

    def test_default_prefix_from_name(self):
        self.assertEqual(self.khp.suggest_ttn_prefix(), "ПКХП")  # «Придніпровський КХП»
        self.assertEqual(Company.objects.get(code="99000103").suggest_ttn_prefix(), "ВЕ")  # «Ворскла-Елеватор»

    def test_start_number_and_new_year(self):
        Company.objects.filter(pk=self.khp.pk).update(ttn_prefix="ПКХП", ttn_start_number=123)
        with transaction.atomic():
            self.assertEqual(next_ttn_number(self.khp, 2027), "ПКХП-2027-000123")
            self.assertEqual(next_ttn_number(self.khp, 2027), "ПКХП-2027-000124")
        Company.objects.filter(pk=self.khp.pk).update(ttn_start_number=1)
        self.assertEqual(next_ttn_number(self.khp, 2028), "ПКХП-2028-000001")  # новий рік — спочатку

    def test_rollback_leaves_no_gap(self):
        Company.objects.filter(pk=self.khp.pk).update(ttn_prefix="ПКХП")
        try:
            with transaction.atomic():
                self.assertEqual(next_ttn_number(self.khp, 2030), "ПКХП-2030-000001")
                raise RuntimeError("рейс не зберігся")
        except RuntimeError:
            pass
        self.assertEqual(next_ttn_number(self.khp, 2030), "ПКХП-2030-000001")
        self.assertEqual(TtnCounter.objects.get(company=self.khp, year=2030).last, 1)

    def test_prefix_unique_and_format(self):
        Company.objects.filter(pk=self.nyva.pk).update(ttn_prefix="НП")
        self.khp.ttn_prefix = "НП"
        with self.assertRaises(ValidationError):
            self.khp.full_clean()
        self.khp.ttn_prefix = "П-1"
        with self.assertRaises(ValidationError):
            self.khp.full_clean()

    def test_order_number_counter(self):
        before = Order.objects.order_by("-number").first().number
        template = Order.objects.get(number=1042)
        template.pk, template.number = None, 0
        template.save()
        self.assertEqual(template.number, before + 1)
        self.assertEqual(Counter.objects.get(key="order").value, before + 1)

    def test_search_by_new_number_platform_code_and_order_ref(self):
        self.login(AGRO)
        trip = Trip.objects.get(allocation__order__number=1042, seq=3)
        for q in (trip.ttn_number, trip.platform_code.lower(), "1042/03"):
            r = self.client.get(reverse("api:trip-list"), {"q": q, "limit": 50}).json()
            self.assertIn(trip.id, [t["id"] for t in r["results"]], q)

    def test_series_settings_admin_only(self):
        url = reverse("api:company-ttn-series", args=[self.nyva.pk])
        self.login(NYVA)
        r = self.client.get(url).json()
        self.assertEqual(r["suggested_prefix"], "НП")
        self.assertTrue(r["can_edit"])
        r = self.client.post(url, {"prefix": "нива", "start_number": "500"}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["prefix"], "НИВА")
        self.assertEqual(r.json()["next_number"][-6:], "000500")
        r = self.client.post(url, {"prefix": "НИ ВА"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)
        # колега без прав адміністратора — лише бачить
        user = get_user_model().objects.create_user("buh@nyva.example", "x-pass-123")
        Membership.objects.create(user=user, company=self.nyva, position=Membership.Position.ACCOUNTANT)
        self.client.force_login(user)
        self.assertFalse(self.client.get(url).json()["can_edit"])
        self.assertEqual(self.client.post(url, {"prefix": "ЗЗ"}, content_type="application/json").status_code, 403)
        # чужа компанія — 404
        self.login(AGRO)
        self.assertEqual(self.client.get(url).status_code, 404)



ZL = "dispatch@zernolog.example"     # перевізник частини замовлення 1042
TERMINAL = "terminal@chzt.example"   # одержувач


class TtnRegistryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.url = reverse("api:ttn-registry")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def rows(self, **params):
        r = self.client.get(self.url, {"limit": 200, **params})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["results"]

    def test_only_own_ttn(self):
        self.login(ZL)
        rows = self.rows()
        self.assertTrue(rows)
        ids = {r["id"] for r in rows}
        zl = Company.objects.get(code="99000109")
        visible = set(Trip.objects.filter(allocation__carrier=zl).exclude(status="cancelled").values_list("id", flat=True))
        self.assertEqual(ids, visible)  # перевізник — лише свої ТТН
        pt_trip = Trip.objects.filter(allocation__carrier__code="99000108").first()
        self.assertNotIn(pt_trip.id, ids)  # чужу ТТН не видно
        self.assertTrue(all(r["my_roles"] == ["carrier"] for r in rows))
        # і за прямим пошуком за номером
        self.assertEqual(self.rows(q=pt_trip.ttn_number), [])

    def test_consignee_sees_only_loaded(self):
        self.login(TERMINAL)
        rows = self.rows()
        self.assertTrue(rows)
        loaded = Trip.objects.filter(pk__in=[r["id"] for r in rows], departed_loading_at__isnull=True)
        self.assertFalse(loaded.exists())  # склад одержувача не бачить заплановані рейси поштучно

    def test_customer_filters(self):
        self.login(AGRO)
        everything = self.rows()
        self.assertTrue(everything)
        # моя роль
        self.assertEqual(self.rows(role="carrier"), [])
        self.assertEqual(len(self.rows(role="customer")), len(everything))
        # стан підписів (у демо-рейсах підписи ставить load_demo_payments — тут ставимо самі)
        delivered = Trip.objects.filter(allocation__order__customer__code="99000101", status="delivered")
        now = timezone.now()
        Trip.objects.filter(pk=delivered.first().pk).update(signed_shipper_at=now, signed_consignee_at=now)
        Trip.objects.filter(pk=delivered.last().pk).update(signed_shipper_at=now, signed_consignee_at=None)
        signed = self.rows(sign="signed")
        self.assertTrue(signed)
        self.assertTrue(all(r["signatures"]["consignee"] for r in signed))
        unsigned = self.rows(sign="unsigned")
        self.assertTrue(all(not any(r["signatures"].values()) for r in unsigned))
        partial = self.rows(sign="partial")
        self.assertEqual(len(signed) + len(unsigned) + len(partial), len(everything))
        # контрагент — за кодом ЄДРПОУ чи назвою
        by_code = self.rows(party="99000109")
        self.assertTrue(by_code)
        self.assertTrue(all("99000109" in (r["carrier"]["code"], r["shipper"]["code"], r["consignee"]["code"],
                                           r["customer"]["code"]) for r in by_code))
        self.assertEqual(len(self.rows(party="Зерно-Логістик")), len(by_code))
        # вантаж
        corn = everything[0]
        cargo_id = Trip.objects.get(pk=corn["id"]).allocation.order.cargo_type_id
        self.assertTrue(all(r["cargo_type"] == corn["cargo_type"] for r in self.rows(cargo=cargo_id)))
        # період (дата рейсу)
        day = corn["date"]
        self.assertTrue(all(r["date"] == day for r in self.rows(date_from=day, date_to=day)))
        # текстовий пошук за кодом платформи
        self.assertEqual([r["id"] for r in self.rows(q=corn["platform_code"])], [corn["id"]])

    def test_excel(self):
        self.login(AGRO)
        r = self.client.get(reverse("api:report", args=["ttn"]), {"sign": "signed"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        r = self.client.get(reverse("api:report", args=["ttn"]), {"format": "csv", "role": "customer"})
        self.assertEqual(r.status_code, 200)
        text = b"".join(r.streaming_content).decode("utf-8-sig") if r.streaming else r.content.decode("utf-8-sig")
        self.assertIn("№ ТТН", text)

    def test_anonymous(self):
        self.assertIn(self.client.get(self.url).status_code, (401, 403))
