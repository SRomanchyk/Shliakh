"""Години вікна завантаження й зміна вікна замовником (хвиля 4, рішення 29.12.2026 хвиль 2 і 3)."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditEntry
from companies.models import Company
from fleet.models import Tractor
from notifications.models import DriverNotice, Notification
from orders import services as order_services
from orders.models import Allocation, Offer, Order
from trips.models import Trip

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник 99000108
NYVA = "agronom@nyva.example"            # відправник (тік «Нива Полтавщини»)
D, T = datetime.date, datetime.time


class LoadingHoursTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=io.StringIO())
        cls.base = Order.objects.get(number=1042)
        cls.pt = Company.objects.get(code="99000108")
        cls.tractor = Tractor.objects.get(plate="BH2731EK")

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def order(self, **kw) -> Order:
        b = self.base
        fields = dict(
            customer=b.customer, shipper=b.shipper, consignee=b.consignee, loading_point=b.loading_point,
            unloading_point=b.unloading_point, cargo_type=b.cargo_type, cargo_name="Кукурудза",
            cargo_price_per_t=Decimal(8000), total_t=Decimal(50), trip_t=Decimal(25), body="grain",
            date_from=D(2026, 12, 16), date_to=D(2026, 12, 23),
        )
        fields.update(kw)
        return Order.objects.create(**fields)

    def in_progress(self, **kw) -> tuple[Order, Allocation]:
        order = order_services.publish(self.order(**kw))
        offer = Offer.objects.create(order=order, carrier=self.pt, rate=1900, trips=order.planned_trips)
        a = order_services.accept_offer(offer)
        order_services.sign_contract(a, "customer")
        order_services.sign_contract(a, "carrier")
        order.refresh_from_db()
        return order, Allocation.objects.get(pk=a.pk)

    def trip(self, a, day=D(2026, 12, 18)) -> Trip:
        t = Trip(allocation=a, tractor=self.tractor, date=day)
        t.full_clean()
        t.save()
        return t

    def window(self, order, **data):
        return self.client.post(reverse("api:order-window", args=[order.pk]), data, content_type="application/json")

    # --- поля й показ ----------------------------------------------------------------------

    def test_display_and_validation(self):
        o = self.order(loading_time_from=T(8), loading_time_to=T(14))
        self.assertEqual(o.loading_hours, "з 08:00 до 14:00")
        self.assertEqual(o.loading_window_display, "16.12–23.12.2026, з 08:00 до 14:00")
        o.loading_time_to = None
        self.assertEqual(o.loading_hours, "з 08:00")
        o.loading_time_from, o.loading_time_to = None, None
        self.assertEqual(o.loading_window_display, "16.12–23.12.2026")  # старі замовлення — без годин
        o.loading_time_from, o.loading_time_to = T(14), T(8)
        with self.assertRaises(ValidationError) as e:
            o.full_clean()
        self.assertIn("loading_time_to", e.exception.message_dict)

    def test_create_order_with_hours_and_show_in_detail_and_ttn(self):
        self.login(AGRO)
        b = self.base
        r = self.client.post(reverse("api:order-create"), {
            "shipper": b.shipper_id, "consignee": b.consignee_id, "loading_point": b.loading_point_id,
            "unloading_point": b.unloading_point_id, "cargo_type": b.cargo_type_id, "cargo_name": "Кукурудза",
            "cargo_price_per_t": "8000", "total_t": "50", "trip_t": "25", "body": "grain",
            "date_from": "2026-12-16", "date_to": "2026-12-23", "loading_time_from": "08:00", "loading_time_to": "14:00",
        }, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content[:300])
        data = r.json()
        self.assertEqual(data["loading_time_from"], "08:00:00")
        self.assertEqual(data["loading_window_display"], "16.12–23.12.2026, з 08:00 до 14:00")
        order, a = self.in_progress(loading_time_from=T(8), loading_time_to=T(14))
        self.assertEqual(self.trip(a).build_ttn()["loading_hours"], "з 08:00 до 14:00")

    # --- зміна вікна -----------------------------------------------------------------------

    def test_change_hours_notifies_carrier_shipper_and_driver_with_sound(self):
        order, a = self.in_progress(loading_time_from=T(8), loading_time_to=T(14))
        trip = self.trip(a)
        self.login(AGRO)
        r = self.window(order, loading_time_from="10:00", loading_time_to="16:00", reason="Елеватор приймає пізніше")
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(r.json()["loading_window_display"], "16.12–23.12.2026, з 10:00 до 16:00")
        order.refresh_from_db()
        self.assertEqual((order.loading_time_from, order.loading_time_to), (T(10), T(16)))
        self.assertEqual((order.date_from, order.date_to), (D(2026, 12, 16), D(2026, 12, 23)))  # дати — без змін
        # журнал дій
        entry = AuditEntry.objects.get(action="order_window_changed")
        self.assertIn("з 08:00 до 14:00", entry.message)
        # перевізник і відправник — сповіщення в кабінеті
        kinds = Notification.objects.filter(kind=Notification.Kind.ORDER_WINDOW)
        self.assertTrue(kinds.filter(company=self.pt).exists())
        self.assertTrue(kinds.filter(company=order.shipper).exists())
        self.assertIn("Елеватор приймає пізніше", kinds.filter(company=self.pt).first().text)
        self.assertFalse(kinds.filter(company=order.customer).exists())
        # водій — зі звуком: змінилися години
        notice = DriverNotice.objects.get(trip=trip, kind="loading_window")
        self.assertTrue(notice.sound)
        self.assertIn("з 10:00 до 16:00", notice.text)

    def test_change_dates_only_notifies_driver_without_sound(self):
        order, a = self.in_progress(loading_time_from=T(8), loading_time_to=T(14))
        trip = self.trip(a)
        self.login(AGRO)
        r = self.window(order, date_to="2026-12-27", reason="Продовжуємо відвантаження")
        self.assertEqual(r.status_code, 200, r.content[:300])
        order.refresh_from_db()
        self.assertEqual(order.date_to, D(2026, 12, 27))
        self.assertFalse(DriverNotice.objects.get(trip=trip, kind="loading_window").sound)

    def test_rules(self):
        order, a = self.in_progress()
        self.trip(a, D(2026, 12, 20))
        self.login(AGRO)
        # без причини
        r = self.window(order, loading_time_from="09:00")
        self.assertEqual(r.status_code, 400)
        self.assertIn("причину", r.json()["detail"])
        # нічого не змінилося
        r = self.window(order, date_from="2026-12-16", reason="Просто так")
        self.assertEqual(r.status_code, 400)
        # запланований рейс опиняється поза новим періодом
        r = self.window(order, date_to="2026-12-19", reason="Скорочуємо період")
        self.assertEqual(r.status_code, 400)
        self.assertIn("поза новим вікном", r.json()["detail"])
        # години навпаки
        r = self.window(order, loading_time_from="15:00", loading_time_to="09:00", reason="Помилка")
        self.assertEqual(r.status_code, 400)
        # перевізник і відправник змінити не можуть
        for email in (PT, NYVA):
            self.login(email)
            self.assertIn(self.window(order, loading_time_from="09:00", reason="Хочу інакше").status_code, (403, 404))
        # закрите замовлення
        Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
        self.login(AGRO)
        self.assertEqual(self.window(order, loading_time_from="09:00", reason="Пізно").status_code, 400)

    def test_draft_changes_without_reason_and_notifications(self):
        order = self.order()
        self.login(AGRO)
        r = self.window(order, loading_time_from="07:30")
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual(r.json()["loading_window_display"], "16.12–23.12.2026, з 07:30")
        self.assertFalse(Notification.objects.filter(kind=Notification.Kind.ORDER_WINDOW).exists())
