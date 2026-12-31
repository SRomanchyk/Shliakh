"""Відвантаження (В-3) і приймання (О-3) з кабінетів, підписи е-ТТН (імітація)."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from fleet.models import DriverAccess
from trips.models import Trip, TripEvent

AGRO = "logist@agro-shid.example"        # замовник
ZL = "dispatch@zernolog.example"         # перевізник рейсу
NYVA = "agronom@nyva.example"            # відправник
TERMINAL = "terminal@chzt.example"       # одержувач
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний


class AcceptanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.get(allocation__order__number=1042, seq=9)  # Зерно-Логістик, зараз «Завантаження»

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def step(self, step, data=None):
        return self.client.post(reverse("api:trip-step", args=[self.trip.id, step]), data or {},
                                content_type="application/json")

    def test_whole_trip_by_shipper_and_consignee(self):
        self.login(AGRO)
        self.assertEqual(self.step("load", {"weight": "25"}).status_code, 403)  # замовник не вантажить
        self.login(MLYN)
        self.assertEqual(self.step("load", {"weight": "25"}).status_code, 404)

        self.login(NYVA)
        r = self.step("load", {"weight": "25,1", "ticket": "Н-501"})
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual(data["status"], "in_transit")
        self.assertTrue(data["ttn_fixed"])
        self.assertEqual(data["my_roles"], ["shipper"])
        self.assertIsNotNone(self.step("sign").json()["signed_shipper_at"])
        self.assertEqual(self.step("sign").status_code, 400)  # двічі не підписують
        self.assertEqual(self.step("deliver", {"weight": "25"}).status_code, 403)  # приймає одержувач

        self.login(TERMINAL)
        self.assertEqual(self.step("sign").status_code, 400)  # ще не прийнято
        self.assertEqual(self.step("arrive_unloading").json()["status"], "unloading")
        r = self.step("deliver", {"weight": "24.6", "ticket": "П-88", "damage_note": "Пломба №2 пошкоджена"})
        self.assertEqual(r.json()["status"], "delivered", r.content)
        self.assertEqual(r.json()["damage_note"], "Пломба №2 пошкоджена")
        self.assertIsNotNone(self.step("sign").json()["signed_consignee_at"])

        notes = " ".join(TripEvent.objects.filter(trip=self.trip).values_list("note", flat=True))
        self.assertIn("недостача", notes)          # 25,1 → 24,6: понад норму 0,5 %
        self.assertIn("зауваження в акті", notes)
        self.assertIn("підписав вантажоодержувач", notes)

    def test_carrier_dispatcher_can_step_for_driver(self):
        self.login(ZL)
        self.assertEqual(self.step("load", {"weight": "24.9"}).json()["status"], "in_transit")
        self.assertEqual(self.step("sign").status_code, 403)  # е-ТТН за відправника не підписує

    def test_bad_weight_and_unknown_step(self):
        self.login(NYVA)
        self.assertEqual(self.step("load", {"weight": "сто"}).status_code, 400)
        self.assertEqual(self.step("load", {"weight": "250"}).status_code, 400)
        self.assertEqual(self.step("teleport").status_code, 404)

    def test_driver_signs_after_loading(self):
        token = DriverAccess.issue(self.trip.driver)
        url = reverse("api:driver-step", args=[token, self.trip.id, "sign"])
        self.assertEqual(self.client.post(url).status_code, 400)  # ще не завантажено
        self.login(NYVA)
        self.step("load", {"weight": "25"})
        self.client.logout()
        r = self.client.post(url)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIsNotNone(r.json()["signed_driver_at"])


class ContractDocTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=io.StringIO())
        from orders.models import Allocation
        cls.zl_part = Allocation.objects.get(order__number=1042, carrier__code="99000109")

    def get(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))
        return self.client.get(reverse("api:allocation-contract", args=[self.zl_part.id]))

    def test_only_parties_see_contract(self):
        self.assertEqual(self.get(AGRO).json()["rate"], 1900)
        self.assertEqual(self.get(ZL).json()["carrier"]["code"], "99000109")
        self.assertEqual(self.get(NYVA).status_code, 404)                   # відправник — не сторона договору
        self.assertEqual(self.get("dispatch@pivdentrans.example").status_code, 404)  # інший перевізник
