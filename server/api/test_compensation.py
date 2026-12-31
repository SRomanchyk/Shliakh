"""Компенсації з кабінету (задача 2.7): хто бачить претензію й акт, хто підписує, «Фінанси» (утримано /
до виплати — лише показ), реєстр компенсацій у Excel, поля замовлення й договору-заявки, сповіщення."""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from companies.models import Membership
from notifications.models import Notification
from orders.models import Order
from trips.models import Compensation, Dispute, Trip

AGRO = "logist@agro-shid.example"        # замовник 1042 (сам у компанії — може все)
PT = "dispatch@pivdentrans.example"      # перевізник 1042/01–08 (сам у компанії)
TERMINAL = "terminal@chzt.example"       # одержувач 1042
ZL = "dispatch@zernolog.example"         # інший перевізник


# демо-рейси доставлено давно; строк спору про недостачу (24 год) перевіряє api/test_shortage_deadline.py
@override_settings(PLATFORM_FEE_PER_T="10", SHORTAGE_DISPUTE_HOURS=24 * 3650)
class CompensationApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        call_command("load_demo_payments", stdout=io.StringIO())
        cls.trip = Trip.objects.get(allocation__order__number=1042, seq=3)  # у демо: 25,30 → 25,02 т

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, name, pk, data=None):
        return self.client.post(reverse(name, args=[pk]), data or {}, content_type="application/json")

    def get(self, name, pk):
        return self.client.get(reverse(name, args=[pk]))

    def open_shortage(self, email=AGRO):
        self.login(email)
        r = self.post("api:trip-dispute", self.trip.id, {"reason": "shortage", "description": "Недостача 280 кг"})
        self.assertEqual(r.status_code, 200, r.content)
        return Dispute.objects.get(trip=self.trip, reason="shortage")

    def test_full_flow_from_cabinet(self):
        d = self.open_shortage()
        data = self.get("api:trip-compensations", self.trip.id).json()
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertEqual((item["state"], item["docs"]), ("claim", ["claim"]))
        self.assertEqual(Decimal(str(item["claimed_amount"])), Decimal("1285.20"))
        doc = self.get("api:compensation", item["id"]).json()
        self.assertEqual(doc["calc"]["over_t"], "0.153")
        self.assertEqual(doc["trip"]["ttn_number"], Trip.objects.get(allocation__order__number=1042, seq=3).ttn_number)
        # перевізник отримав сповіщення про претензію з сумою
        self.assertTrue(Notification.objects.filter(company=self.trip.carrier, text__contains="Претензія").exists())

        self.login(PT)
        self.assertEqual(self.post("api:dispute-respond", d.id, {"agree": True}).status_code, 200)
        item = self.get("api:trip-compensations", self.trip.id).json()["items"][0]
        self.assertEqual(item["state"], "settlement")
        self.assertTrue(item["actions"]["sign_carrier"])
        self.assertFalse(item["actions"]["method"])  # спосіб обирає замовник
        r = self.post("api:compensation-method", item["id"], {"method": "separate"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.post("api:compensation-sign", item["id"]).status_code, 200)

        self.login(AGRO)
        item = self.get("api:trip-compensations", self.trip.id).json()["items"][0]
        self.assertTrue(item["actions"]["sign_customer"])
        self.assertFalse(item["actions"]["method"])  # перевізник уже підписав
        data = self.post("api:compensation-sign", item["id"]).json()
        self.assertEqual(data["items"][0]["state"], "signed")

        # «Фінанси»: у замовника й перевізника — утримано й до виплати
        for email, side in [(AGRO, "customer"), (PT, "carrier")]:
            self.login(email)
            rows = self.client.get(reverse("api:finance"), {"side": side, "q": "1042/03"}).json()[side]["rows"]
            row = next(r for r in rows if r["ttn_number"] == Trip.objects.get(allocation__order__number=1042, seq=3).ttn_number)
            self.assertEqual(Decimal(str(row["compensation"]["withheld"])), Decimal("1285.20"))
            self.assertEqual(Decimal(str(row["compensation"]["payout"])),
                             Decimal(str(row["freight"])) - Decimal("1285.20"))

    def test_visibility(self):
        self.open_shortage()
        comp = Compensation.objects.get()
        for email in (TERMINAL, ZL):
            with self.subTest(email=email):
                self.login(email)
                r = self.get("api:compensation", comp.id)
                self.assertIn(r.status_code, (403, 404))
        self.login(TERMINAL)
        self.assertEqual(self.get("api:trip-compensations", self.trip.id).json()["items"], [])
        # диспетчер у компанії з кількома людьми сум не бачить — і компенсацій теж
        user = get_user_model().objects.create_user(email="disp2@agro-shid.example", password="x")
        Membership.objects.create(user=user, company=self.trip.order.customer, position=Membership.Position.DISPATCHER)
        self.client.force_login(user)
        self.assertEqual(self.get("api:compensation", comp.id).status_code, 403)

    def test_manual_claim_after_consignee_dispute(self):
        d = self.open_shortage(TERMINAL)
        self.assertFalse(Compensation.objects.exists())
        self.login(AGRO)
        data = self.get("api:trip-compensations", self.trip.id).json()
        self.assertEqual([x["id"] for x in data["can_claim"]], [d.id])
        self.login(PT)
        self.assertEqual(self.post("api:dispute-claim", d.id).status_code, 403)
        self.login(AGRO)
        r = self.post("api:dispute-claim", d.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["items"][0]["state"], "claim")
        self.assertEqual(self.post("api:dispute-claim", d.id).status_code, 400)

    def test_excel_register(self):
        d = self.open_shortage()
        self.login(PT)
        self.post("api:dispute-respond", d.id, {"agree": True})
        for email in (AGRO, PT):
            self.login(email)
            r = self.client.get(reverse("api:report", args=["compensations"]))
            self.assertEqual(r.status_code, 200)
            ws = load_workbook(io.BytesIO(b"".join(r.streaming_content) if r.streaming else r.content)).active
            rows = list(ws.iter_rows(values_only=True))
            self.assertEqual(rows[0][0], "№ документа")
            self.assertEqual(rows[1][1], Trip.objects.get(allocation__order__number=1042, seq=3).ttn_number)
            self.assertEqual(Decimal(str(rows[1][10])), Decimal("1285.20"))
        self.login(TERMINAL)  # одержувач — не сторона договору: файл без рядків
        r = self.client.get(reverse("api:report", args=["compensations"]))
        self.assertEqual(r.status_code, 200)
        rows = list(load_workbook(io.BytesIO(b"".join(r.streaming_content) if r.streaming else r.content))
                    .active.iter_rows(values_only=True))
        self.assertEqual(len(rows), 1)

    def test_order_terms_in_api_and_create(self):
        self.login(AGRO)
        o = self.client.get(reverse("api:order-detail", args=[self.trip.order.id])).json()
        self.assertEqual(o["freight_weight"], "min")
        self.assertIsNone(o["natural_loss_percent"])
        self.assertEqual(Decimal(str(o["loss_norm_percent"])), Decimal("0.5"))
        base = Order.objects.get(pk=self.trip.order.pk)
        r = self.client.post(reverse("api:order-create"), {
            "shipper": base.shipper_id, "consignee": base.consignee_id, "loading_point": base.loading_point_id,
            "unloading_point": base.unloading_point_id, "cargo_type": base.cargo_type_id, "cargo_name": "Кукурудза",
            "total_t": "50", "trip_t": "25", "body": "grain", "date_from": "2027-01-10", "date_to": "2027-01-12",
            "natural_loss_percent": "0.3", "scale_tolerance_percent": "0.1", "freight_weight": "loaded",
            "publish": True,
        }, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # без ціни вантажу зерно не опублікувати (ПС-13)
        self.assertIn("cargo_price_per_t", r.json()["errors"])
