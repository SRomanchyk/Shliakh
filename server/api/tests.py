"""Правило «кожен бачить лише своє» на демо-даних.

Учасники замовлення 1042 (300 т кукурудзи, Нива → термінал Чорноморськ):
замовник Агро-Схід, перевізники Південьтранс-Агро (8 рейсів) і Зерно-Логістик (4),
Дніпро-Карго подав пропозицію, але її не прийняли.
"""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from companies.models import Company, Membership
from fleet.models import Driver, Tractor
from orders.models import Order
from points.models import Point
from trips.models import Trip

AGRO = "logist@agro-shid.example"           # замовник
PT = "dispatch@pivdentrans.example"         # перевізник, 8 рейсів у 1042
ZL = "dispatch@zernolog.example"            # перевізник, 4 рейси в 1042
DK = "dispatch@dnipro-cargo.example"        # перевізник 1036; у 1042 пропозицію відхилено
NYVA = "agronom@nyva.example"               # відправник 1042
TERMINAL = "terminal@chzt.example"          # одержувач 1042
MLYN = "lab@stolychnyi-mlyn.example"        # одержувач 1047, до 1042 не причетний


class AccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=io.StringIO())
        cls.order = Order.objects.get(number=1042)
        cls.pt = Company.objects.get(code="99000108")
        cls.zl = Company.objects.get(code="99000109")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def get(self, name, *args, **params):
        return self.client.get(reverse(f"api:{name}", args=args), params)

    # --- вхід ---

    def test_anonymous_gets_nothing(self):
        for name in ["me", "order-list", "trip-list", "tractor-list"]:
            self.assertIn(self.get(name).status_code, (401, 403), name)

    def test_me_lists_own_companies(self):
        self.login(ZL)
        data = self.get("me").json()
        self.assertEqual([m["company"]["code"] for m in data["memberships"]], ["99000109"])
        self.assertEqual(data["memberships"][0]["company"]["roles"], ["перевізник"])

    def test_inactive_membership_sees_nothing(self):
        Membership.objects.filter(user__email=ZL).update(is_active=False)
        self.login(ZL)
        self.assertEqual(self.get("tractor-list").json(), [])
        self.assertEqual(self.get("order-list").json(), [])

    # --- автопарк ---

    def test_carrier_sees_only_own_fleet(self):
        self.login(ZL)
        plates = {t["plate"] for t in self.get("tractor-list").json()}
        own = set(Tractor.objects.filter(carrier=self.zl).values_list("plate", flat=True))
        self.assertEqual(plates, own)
        self.assertTrue(own)
        drivers = self.get("driver-list").json()
        self.assertTrue(all(d["carrier"] == self.zl.id for d in drivers))
        for name in ["trailer-list", "driver-assignment-list", "trailer-coupling-list"]:
            self.assertTrue(self.get(name).json(), name)

    def test_foreign_fleet_by_direct_link_is_not_found(self):
        self.login(ZL)
        tractor = Tractor.objects.filter(carrier=self.pt).first()
        driver = Driver.objects.filter(carrier=self.pt).first()
        self.assertEqual(self.get("tractor-detail", tractor.id).status_code, 404)
        self.assertEqual(self.get("driver-detail", driver.id).status_code, 404)

    def test_customer_has_no_fleet_list(self):
        self.login(AGRO)
        self.assertEqual(self.get("tractor-list").json(), [])
        tractor = Tractor.objects.filter(carrier=self.pt).first()
        self.assertEqual(self.get("tractor-detail", tractor.id).status_code, 404)

    def test_scans_are_not_exposed_as_links(self):
        self.login(ZL)
        tractor = self.get("tractor-list").json()[0]
        self.assertNotIn("reg_cert_scan", tractor)
        self.assertIn("has_reg_cert_scan", tractor)

    # --- точки й компанії ---

    def test_points_only_own(self):
        self.login(NYVA)
        points = self.get("point-list").json()
        nyva = Company.objects.get(code="99000102")
        self.assertEqual({p["company"] for p in points}, {nyva.id})
        foreign = Point.objects.exclude(company=nyva).first()
        self.assertEqual(self.get("point-detail", foreign.id).status_code, 404)

    def test_companies_only_own(self):
        self.login(ZL)
        self.assertEqual([c["code"] for c in self.get("company-list").json()], ["99000109"])
        self.assertEqual(self.get("company-detail", self.pt.id).status_code, 404)

    # --- замовлення ---

    def order_numbers(self, email):
        self.login(email)
        return {o["number"] for o in self.get("order-list").json()}

    def test_order_visibility_by_participation(self):
        self.assertEqual(self.order_numbers(AGRO), {1036, 1042, 1047, 1048})
        self.assertEqual(self.order_numbers(ZL), {1042})          # 1048 — лише пропозиція
        self.assertEqual(self.order_numbers(DK), {1036})          # у 1042 відхилено
        self.assertEqual(self.order_numbers(NYVA), {1042})
        self.assertIn(1042, self.order_numbers(TERMINAL))
        self.assertNotIn(1042, self.order_numbers(MLYN))

    def test_unrelated_company_gets_404_for_order(self):
        self.login(MLYN)
        self.assertEqual(self.get("order-detail", self.order.id).status_code, 404)

    def test_customer_sees_all_prices_and_offers(self):
        self.login(AGRO)
        data = self.get("order-detail", self.order.id).json()
        self.assertEqual(data["my_roles"], ["customer"])
        self.assertEqual(len(data["allocations"]), 2)
        self.assertTrue(all(a["rate"] is not None for a in data["allocations"]))
        self.assertEqual(len(data["offers"]), 3)

    def test_carrier_sees_only_own_part_and_price(self):
        self.login(ZL)
        data = self.get("order-detail", self.order.id).json()
        self.assertEqual(data["my_roles"], ["carrier"])
        self.assertEqual([a["carrier"]["code"] for a in data["allocations"]], ["99000109"])
        self.assertEqual(data["allocations"][0]["rate"], 1900)
        self.assertEqual([o["carrier"]["code"] for o in data["offers"]], ["99000109"])
        self.assertIsNone(data["budget_rate"])

    def test_shipper_sees_carriers_but_no_freight_price(self):
        self.login(NYVA)
        data = self.get("order-detail", self.order.id).json()
        self.assertEqual(data["my_roles"], ["shipper"])
        self.assertEqual(len(data["allocations"]), 2)
        self.assertTrue(all(a["rate"] is None and a["amount"] is None for a in data["allocations"]))
        self.assertEqual(data["offers"], [])
        self.assertIsNone(data["budget_rate"])
        self.assertEqual(data["cargo_price_per_t"], 8400)  # вартість вантажу відправник бачить

    def test_carriers_column_follows_visibility(self):
        self.login(AGRO)
        row = next(o for o in self.get("order-list").json() if o["number"] == 1042)
        self.assertEqual(len(row["carriers"]), 2)
        self.login(ZL)
        row = next(o for o in self.get("order-list").json() if o["number"] == 1042)
        self.assertEqual(row["carriers"], ["ТОВ «Зерно-Логістик»"])

    # --- рейси ---

    def trip_ttns(self, email):
        self.login(email)
        return {t["ttn_number"] for t in self.get("trip-list").json()}

    def test_trip_visibility(self):
        all_1042 = set(Trip.objects.filter(allocation__order=self.order).values_list("ttn_number", flat=True))
        zl_1042 = set(Trip.objects.filter(allocation__order=self.order, allocation__carrier=self.zl)
                      .values_list("ttn_number", flat=True))
        self.assertTrue(all_1042 <= self.trip_ttns(AGRO))
        self.assertEqual(self.trip_ttns(ZL), zl_1042)
        # відправник (не замовник) — лише машини, що ще не виїхали від нього (хвиля Д-1)
        not_left = set(Trip.objects.filter(allocation__order=self.order, departed_loading_at__isnull=True)
                       .values_list("ttn_number", flat=True))
        self.assertEqual(self.trip_ttns(NYVA), not_left)
        self.assertEqual(self.trip_ttns(MLYN), set())

    def test_trip_filter_by_order_stays_scoped(self):
        self.login(ZL)
        ttns = {t["ttn_number"] for t in self.get("trip-list", order=self.order.id).json()}
        own = set(Trip.objects.filter(allocation__order=self.order, allocation__carrier=self.zl)
                  .values_list("ttn_number", flat=True))
        self.assertEqual(ttns, own)

    def test_foreign_trip_by_direct_link_is_not_found(self):
        trip = Trip.objects.filter(allocation__order=self.order, allocation__carrier=self.pt).first()
        self.login(ZL)
        self.assertEqual(self.get("trip-detail", trip.id).status_code, 404)
        self.login(MLYN)
        self.assertEqual(self.get("trip-detail", trip.id).status_code, 404)

    def test_driver_phone_for_carrier_and_customer(self):
        """Телефон — перевізнику й замовнику (зв'язок у дорозі), посвідчення — лише перевізнику (хвиля Д-1)."""
        trip = Trip.objects.filter(allocation__order=self.order, allocation__carrier=self.zl).first()
        self.login(ZL)
        driver = self.get("trip-detail", trip.id).json()["driver"]
        self.assertIn("phone", driver)
        self.assertIn("license", driver)
        self.login(AGRO)
        driver = self.get("trip-detail", trip.id).json()["driver"]
        self.assertIn("name", driver)
        self.assertIn("phone", driver)
        self.assertNotIn("license", driver)

    def test_position_only_during_trip(self):
        self.login(AGRO)
        for trip in self.get("trip-list").json():
            if trip["status"] in ("planned", "delivered", "cancelled"):
                self.assertIsNone(trip["position"], trip["ttn_number"])
        moving = self.get("trip-list", status="in_transit").json()
        self.assertTrue(moving)
        self.assertTrue(any(t["position"] for t in moving))

    def test_trip_detail_has_ttn(self):
        trip = Trip.objects.filter(allocation__order=self.order, status=Trip.Status.DELIVERED).first()
        self.login(AGRO)
        data = self.get("trip-detail", trip.id).json()
        self.assertTrue(data["ttn_fixed"])
        self.assertEqual(data["ttn"]["consignee"]["code"], "99000105")
        self.assertTrue(data["events"])
        self.assertEqual(set(data["route"]), {"from", "to", "distance_km", "road_path"})
        self.assertIsNotNone(data["route"]["to"]["lat"])


class AuthTests(TestCase):
    """Вхід поштою й паролем і демо-вхід (лише в режимі розробки)."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_companies", stdout=io.StringIO())
        User = get_user_model()
        cls.real = User.objects.create_user(email="Owner@Shliakh.test", password="test-only-pass-123")

    def setUp(self):
        self.client = self.client_class(enforce_csrf_checks=True)

    def csrf(self):
        self.client.get(reverse("api:csrf"))
        return {"HTTP_X_CSRFTOKEN": self.client.cookies["csrftoken"].value}

    def post(self, name, data, headers=None):
        return self.client.post(reverse(f"api:{name}"), data, content_type="application/json", **(headers or {}))

    def test_login_with_password_case_insensitive_email(self):
        r = self.post("login", {"email": "owner@shliakh.test", "password": "test-only-pass-123"}, self.csrf())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(reverse("api:me")).json()["email"], self.real.email)

    def test_wrong_password(self):
        r = self.post("login", {"email": "owner@shliakh.test", "password": "nope"}, self.csrf())
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(reverse("api:me")).status_code, 403)

    def test_login_requires_csrf(self):
        r = self.post("login", {"email": "owner@shliakh.test", "password": "test-only-pass-123"})
        self.assertEqual(r.status_code, 403)

    def test_logout(self):
        h = self.csrf()
        self.post("login", {"email": "owner@shliakh.test", "password": "test-only-pass-123"}, h)
        self.post("logout", {}, {"HTTP_X_CSRFTOKEN": self.client.cookies["csrftoken"].value})
        self.assertEqual(self.client.get(reverse("api:me")).status_code, 403)

    def test_demo_login_disabled_outside_debug(self):
        self.assertEqual(self.client.get(reverse("api:demo-users")).status_code, 404)
        r = self.post("demo-login", {"email": "dispatch@zernolog.example"}, self.csrf())
        self.assertEqual(r.status_code, 404)

    @override_settings(DEBUG=True)
    def test_demo_login_in_debug(self):
        users = self.client.get(reverse("api:demo-users")).json()
        self.assertEqual(len(users), 11)
        self.assertNotIn("Owner@Shliakh.test", [u["email"] for u in users])
        r = self.post("demo-login", {"email": "dispatch@zernolog.example"}, self.csrf())
        self.assertEqual(r.status_code, 200)
        me = self.client.get(reverse("api:me")).json()
        self.assertEqual(me["memberships"][0]["company"]["code"], "99000109")

    @override_settings(DEBUG=True)
    def test_demo_login_refuses_real_accounts(self):
        r = self.post("demo-login", {"email": "Owner@Shliakh.test"}, self.csrf())
        self.assertEqual(r.status_code, 404)
