"""Завершення й скасування замовлення (агент 1, хвиля В)."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from companies.models import Company
from fleet.models import Tractor
from notifications.models import Notification
from orders import services as order_services
from orders.models import Allocation, Offer, Order
from trips import services as trip_services
from trips.models import Dispute, Trip

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник 99000108
ZL = "dispatch@zernolog.example"         # інший перевізник
NYVA = "agronom@nyva.example"            # відправник
D = datetime.date


class OrderClosingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=io.StringIO())
        cls.base = Order.objects.get(number=1042)
        cls.pt = Company.objects.get(code="99000108")
        cls.zl = Company.objects.get(code="99000109")
        cls.tractors = [Tractor.objects.get(plate="BH2731EK"), Tractor.objects.get(plate="BH6604EM")]

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def post(self, name, pk, data=None):
        return self.client.post(reverse(f"api:{name}", args=[pk]), data or {}, content_type="application/json")

    def published(self, total="50", trip_t="25"):
        b = self.base
        return order_services.publish(Order.objects.create(
            customer=b.customer, shipper=b.shipper, consignee=b.consignee, loading_point=b.loading_point,
            unloading_point=b.unloading_point, cargo_type=b.cargo_type, cargo_name="Кукурудза", cargo_price_per_t=Decimal(8000),
            total_t=Decimal(total), trip_t=Decimal(trip_t), body="grain",
            date_from=D(2026, 12, 16), date_to=D(2026, 12, 23),
        ))

    def in_progress(self, **kw) -> tuple[Order, Allocation]:
        order = self.published(**kw)
        offer = Offer.objects.create(order=order, carrier=self.pt, rate=1900, trips=order.planned_trips)
        a = order_services.accept_offer(offer)
        order_services.sign_contract(a, "customer")
        order_services.sign_contract(a, "carrier")
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.IN_PROGRESS)
        return order, Allocation.objects.get(pk=a.pk)

    def trip(self, a, i) -> Trip:
        t = Trip(allocation=a, tractor=self.tractors[i], date=D(2026, 12, 18))
        t.full_clean()
        t.save()
        return t

    def drive(self, t, weight, unloaded=None):
        trip_services.arrive_loading(t)
        trip_services.load(t, Decimal(weight))
        trip_services.arrive_unloading(t)
        trip_services.deliver(t, Decimal(unloaded or weight))

    def status(self, order):
        order.refresh_from_db()
        return order.status

    # --- автоматичне завершення ---

    def test_auto_by_weight_notifies_carrier_and_customer(self):
        order, a = self.in_progress()
        self.drive(self.trip(a, 0), "25")
        self.assertEqual(self.status(order), Order.Status.IN_PROGRESS)
        self.drive(self.trip(a, 1), "24.6")  # 49,6 т з 50 — у межах допуску 2 %
        self.assertEqual(self.status(order), Order.Status.COMPLETED)
        self.assertIsNone(order.closed_by)
        self.assertIsNotNone(order.closed_at)
        self.assertIn("Автоматично", order.close_reason)
        kinds = Notification.objects.filter(kind=Notification.Kind.ORDER_CLOSED)
        self.assertTrue(kinds.filter(company=self.pt).exists())
        self.assertTrue(kinds.filter(company=order.customer).exists())
        self.assertTrue(AuditEntry.objects.filter(action="order_completed", object_id=str(order.pk)).exists())

    def test_weight_reached_but_trip_still_open_waits(self):
        order, a = self.in_progress(total="30")  # 2 рейси по 25 т
        second = self.trip(a, 1)
        self.drive(self.trip(a, 0), "30")  # обсяг уже доставлено першим рейсом
        self.assertEqual(self.status(order), Order.Status.IN_PROGRESS)  # другий рейс ще заплановано
        self.login(PT)
        r = self.post("trip-cancel", second.pk)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.status(order), Order.Status.COMPLETED)  # скасовано останній — завершилось

    def test_auto_by_trip_count_even_if_weight_short(self):
        order, a = self.in_progress()
        self.drive(self.trip(a, 0), "23")
        self.drive(self.trip(a, 1), "23")  # 46 т з 50, але доставлено 2 з 2 рейсів за договором
        self.assertEqual(self.status(order), Order.Status.COMPLETED)

    def test_open_dispute_blocks_auto_completion(self):
        order, a = self.in_progress()
        first = self.trip(a, 0)
        self.drive(first, "25")
        # Перший рейс доставлено, але закрили — бо другий ще не поїхав; відкриваємо спір за першим
        dispute = trip_services.open_dispute(first, order.consignee, Dispute.Role.CONSIGNEE, "shortage",
                                             "Недостача на вагах")
        self.drive(self.trip(a, 1), "25")
        self.assertEqual(self.status(order), Order.Status.IN_PROGRESS)
        state = trip_services.completion_state(order)
        self.assertFalse(state["can_complete"])
        self.assertTrue(any("спор" in b for b in state["blockers"]))
        trip_services.resolve_dispute(dispute, "Недостача в межах норми", reject=True)
        # рішення оператора рекомендаційне: поки сторони можуть заперечити, спір відкритий
        self.assertEqual(self.status(order), Order.Status.IN_PROGRESS)
        trip_services.accept_overdue_decisions(timezone.now() + datetime.timedelta(days=6))
        self.assertEqual(self.status(order), Order.Status.COMPLETED)

    # --- ручне завершення ---

    def test_manual_completion_with_reason(self):
        order, a = self.in_progress(total="75")  # 3 рейси
        self.drive(self.trip(a, 0), "25")
        planned = self.trip(a, 1)
        self.login(AGRO)
        r = self.post("order-complete", order.pk, {"reason": "Більше не возимо"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("незавершених рейсів", r.json()["detail"])
        Trip.objects.filter(pk=planned.pk).update(status=Trip.Status.CANCELLED)
        self.assertEqual(self.status(order), Order.Status.IN_PROGRESS)  # 25 т з 75 — само не закрилось

        self.assertEqual(self.post("order-complete", order.pk, {"reason": ""}).status_code, 400)
        self.login(PT)
        self.assertEqual(self.post("order-complete", order.pk, {"reason": "Більше не возимо"}).status_code, 403)
        self.login(AGRO)
        r = self.post("order-complete", order.pk, {"reason": "Залишок зерна продано на місці"})
        self.assertEqual(r.status_code, 200, r.content)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.closed_by.email, AGRO)
        self.assertEqual(order.close_reason, "Залишок зерна продано на місці")
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.ORDER_CLOSED, company=self.pt).exists())
        entry = AuditEntry.objects.get(action="order_completed", object_id=str(order.pk))
        self.assertIn("продано на місці", entry.message)
        # після завершення нові рейси не плануються
        with self.assertRaises(ValidationError):
            self.trip(Allocation.objects.get(pk=a.pk), 0)  # свіжі дані: замовлення вже «Виконано»

    def test_manual_completion_needs_a_delivered_trip(self):
        order, _ = self.in_progress()
        self.login(AGRO)
        r = self.post("order-complete", order.pk, {"reason": "Передумали везти"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("скасуйте", r.json()["detail"])

    # --- скасування ---

    def test_cancel_published_order_rejects_offers_and_notifies(self):
        order = self.published()
        offer = Offer.objects.create(order=order, carrier=self.zl, rate=1900, trips=1)
        self.login(AGRO)
        self.assertEqual(self.post("order-cancel", order.pk, {"reason": "ой"}).status_code, 400)
        self.login(ZL)
        self.assertEqual(self.post("order-cancel", order.pk, {"reason": "Не наше"}).status_code, 404)
        self.login(AGRO)
        r = self.post("order-cancel", order.pk, {"reason": "Покупець відмовився від партії"})
        self.assertEqual(r.status_code, 200, r.content)
        order.refresh_from_db()
        offer.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(offer.status, Offer.Status.REJECTED)
        n = Notification.objects.get(kind=Notification.Kind.ORDER_CLOSED, company=self.zl)
        self.assertIn("Покупець відмовився", n.text)
        self.assertFalse(Notification.objects.filter(kind=Notification.Kind.ORDER_CLOSED,
                                                     company=order.customer).exists())
        self.assertTrue(AuditEntry.objects.filter(action="order_cancelled", object_id=str(order.pk)).exists())
        self.assertEqual(self.post("order-cancel", order.pk, {"reason": "Ще раз скасувати"}).status_code, 400)

    def test_cancel_signed_order_without_trips_blocks_contract_and_trips(self):
        order = self.published()
        offer = Offer.objects.create(order=order, carrier=self.pt, rate=1900, trips=2)
        a = order_services.accept_offer(offer)
        order_services.sign_contract(a, "customer")
        self.login(AGRO)
        r = self.post("order-cancel", order.pk, {"reason": "Контракт на зерно зірвано"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(Notification.objects.filter(kind=Notification.Kind.ORDER_CLOSED, company=self.pt).exists())
        with self.assertRaises(ValidationError):
            order_services.sign_contract(a, "carrier")

    def test_cannot_cancel_after_trip_assigned(self):
        order, a = self.in_progress()
        self.trip(a, 0)
        self.login(AGRO)
        r = self.post("order-cancel", order.pk, {"reason": "Передумали везти"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("призначено рейси", r.json()["detail"])

    def test_cancel_draft_without_notifications(self):
        b = self.base
        order = Order.objects.create(
            customer=b.customer, shipper=b.shipper, consignee=b.consignee, loading_point=b.loading_point,
            unloading_point=b.unloading_point, cargo_type=b.cargo_type, cargo_name="Кукурудза", cargo_price_per_t=Decimal(8000),
            total_t=Decimal(50), body="grain", date_from=D(2026, 12, 16), date_to=D(2026, 12, 23),
        )
        self.login(AGRO)
        self.assertEqual(self.post("order-cancel", order.pk, {"reason": "Чернетка зайва"}).status_code, 200)
        self.assertFalse(Notification.objects.filter(kind=Notification.Kind.ORDER_CLOSED).exists())

    # --- сповіщення відправнику й одержувачу (рішення 28.12.2026) ---

    def closed_to(self, order):
        return set(Notification.objects.filter(kind=Notification.Kind.ORDER_CLOSED, link=f"/cabinet/orders/{order.pk}")
                   .values_list("company_id", flat=True))

    def test_auto_completion_notifies_shipper_and_consignee(self):
        order, a = self.in_progress()
        self.drive(self.trip(a, 0), "25")
        self.drive(self.trip(a, 1), "25")
        self.assertEqual(self.status(order), Order.Status.COMPLETED)
        self.assertTrue({order.shipper_id, order.consignee_id, order.customer_id, self.pt.pk} <= self.closed_to(order))
        n = Notification.objects.filter(kind=Notification.Kind.ORDER_CLOSED, company=order.consignee).first()
        self.assertIn("завершено", n.text)

    def test_manual_completion_notifies_shipper_and_consignee(self):
        order, a = self.in_progress()
        self.drive(self.trip(a, 0), "25")
        self.login(AGRO)
        self.assertEqual(self.post("order-complete", order.pk, {"reason": "Залишок продано"}).status_code, 200)
        to = self.closed_to(order)
        self.assertTrue({order.shipper_id, order.consignee_id, self.pt.pk} <= to)
        self.assertNotIn(order.customer_id, to)

    def test_cancel_notifies_shipper_and_consignee(self):
        order = self.published()
        self.login(AGRO)
        self.assertEqual(self.post("order-cancel", order.pk, {"reason": "Покупець відмовився"}).status_code, 200)
        to = self.closed_to(order)
        self.assertEqual(to, {order.shipper_id, order.consignee_id})  # пропозицій не було — перевізникам нічого
        n = Notification.objects.get(kind=Notification.Kind.ORDER_CLOSED, company=order.shipper)
        self.assertIn("скасовано", n.text)
        self.assertIn("Покупець відмовився", n.text)

    def test_customer_as_shipper_not_notified_of_own_cancel(self):
        order = self.published()
        Order.objects.filter(pk=order.pk).update(shipper=order.customer)
        self.login(AGRO)
        self.assertEqual(self.post("order-cancel", order.pk, {"reason": "Покупець відмовився"}).status_code, 200)
        self.assertEqual(self.closed_to(order), {order.consignee_id})

    # --- картка замовлення ---

    def test_closing_block_in_order_card(self):
        order = self.published()
        Offer.objects.create(order=order, carrier=self.pt, rate=1900, trips=2)
        self.login(AGRO)
        closing = self.client.get(reverse("api:order-detail", args=[order.pk])).json()["closing"]
        self.assertTrue(closing["can_cancel"])
        self.assertFalse(closing["can_complete"])
        self.assertEqual(closing["tolerance_percent"], 2)
        self.login(NYVA)  # відправник бачить, чи закрито, але не кнопки
        closing = self.client.get(reverse("api:order-detail", args=[order.pk])).json()["closing"]
        self.assertNotIn("can_cancel", closing)
        self.assertIsNone(closing["closed_at"])
