import datetime
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from fleet.models import Tractor
from orders import services as order_services
from orders.models import Allocation, Offer, Order

from . import services
from .models import Trip, TripEvent, order_progress

D = datetime.date


class TripTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=StringIO())
        cls.order = Order.objects.get(number=1042)
        cls.pt = cls.order.allocations.get(carrier__code="99000108")
        cls.zl = cls.order.allocations.get(carrier__code="99000109")
        cls.t_pt1 = Tractor.objects.get(plate="BH2731EK")
        cls.t_zl1 = Tractor.objects.get(plate="AE7120KT")

    def trip(self, allocation, tractor, day, **kw):
        t = Trip(allocation=allocation, tractor=tractor, date=day, **kw)
        t.full_clean()
        t.save()
        return t

    def test_trailer_and_driver_taken_from_fleet_on_date(self):
        t = self.trip(self.pt, self.t_pt1, D(2026, 12, 20))
        self.assertEqual(t.trailer.plate, "BH4417XO")      # з 01.12 — зерновоз
        self.assertEqual(t.driver.last_name, "Мартинюк")
        self.assertEqual(t.planned_t, Decimal("25"))
        # хвиля 5: № ТТН у серії відправника на рік (Нива Полтавщини → префікс з назви «НП»), код платформи
        self.assertEqual(t.ttn_number, "НП-2026-000001")
        self.assertEqual(t.order_ref, "1042/01")
        self.assertRegex(t.platform_code, r"^SHL-[A-Z2-7]{4}-[A-Z2-7]{4}$")
        t2 = self.trip(self.pt, self.t_pt1, D(2026, 12, 21))
        self.assertEqual(t2.ttn_number, "НП-2026-000002")
        self.assertNotEqual(t.platform_code, t2.platform_code)

    def test_wrong_body_on_that_date(self):
        # 16.12 — до тягача зчеплено зерновоз; у листопаді був тент, але це поза періодом замовлення
        order = self.order
        with self.assertRaises(ValidationError):
            self.trip(self.pt, self.t_pt1, D(2026, 11, 20))  # дата поза замовленням і тент
        self.assertEqual(order.body, "grain")

    def test_no_subcontractor_tractor(self):
        with self.assertRaises(ValidationError):
            self.trip(self.pt, self.t_zl1, D(2026, 12, 20))  # тягач Зерно-Логістик у частині Південьтрансу

    def test_trips_limited_by_contract(self):
        for i in range(4):
            self.trip(self.zl, self.t_zl1, D(2026, 12, 16 + i))
        with self.assertRaises(ValidationError):
            self.trip(self.zl, self.t_zl1, D(2026, 12, 21))  # за договором лише 4

    def test_unsigned_contract_blocks_trips(self):
        order = Order.objects.get(number=1047)  # договір ще не підписав перевізник
        a = order.allocations.get()
        with self.assertRaises(ValidationError):
            self.trip(a, Tractor.objects.get(plate="BI3318HA"), D(2026, 12, 22))

    def test_full_flow_freezes_ttn_and_logs(self):
        t = self.trip(self.pt, self.t_pt1, D(2026, 12, 20))
        services.arrive_loading(t)
        with self.assertRaises(ValidationError):
            services.deliver(t, Decimal("25"))  # не можна перескочити кроки
        services.load(t, Decimal("25.10"), "Т-1")
        self.assertEqual(t.ttn_data["driver"]["name"], "Мартинюк Олег")
        self.assertEqual(t.ttn_data["cargo"]["quantity"], "25.1")
        self.assertEqual(t.ttn_data["shipper"]["code"], "99000102")
        # хвиля 5: ПДВ вантажу — зі ставки замовлення (кукурудза 14 %), демо-відправник — платник ПДВ
        self.assertEqual((t.ttn_data["cargo"]["vat_rate"], t.ttn_data["cargo"]["vat_percent"]), ("14", "14"))
        # Зміна в довіднику після виїзду не змінює зафіксовану ТТН
        t.order.customer.legal_address = "нова адреса"
        t.order.customer.save()
        t.refresh_from_db()
        self.assertNotEqual(t.ttn["customer"]["address"], "нова адреса")
        services.arrive_unloading(t)
        services.deliver(t, Decimal("25.05"), "В-1")
        self.assertEqual(t.shortage_t, Decimal("0.05"))
        self.assertEqual(TripEvent.objects.filter(trip=t, kind="status").count(), 4)

    def test_order_completes_by_weight(self):
        order = order_services.publish(Order.objects.create(
            customer=self.order.customer, shipper=self.order.shipper, consignee=self.order.consignee,
            loading_point=self.order.loading_point, unloading_point=self.order.unloading_point,
            cargo_type=self.order.cargo_type, cargo_name="Кукурудза", cargo_price_per_t=Decimal(8000), total_t=Decimal(50),
            body="grain", date_from=D(2026, 12, 16), date_to=D(2026, 12, 23),
        ))
        offer = Offer.objects.create(order=order, carrier=self.pt.carrier, rate=1900, trips=2)
        a = order_services.accept_offer(offer)
        order_services.sign_contract(a, "customer")
        order_services.sign_contract(a, "carrier")
        tractors = [self.t_pt1, Tractor.objects.get(plate="BH6604EM")]
        for tr, w in zip(tractors, ["25.00", "24.90"]):
            t = self.trip(Allocation.objects.get(pk=a.pk), tr, D(2026, 12, 18))
            services.arrive_loading(t)
            services.load(t, Decimal(w))
            services.arrive_unloading(t)
            services.deliver(t, Decimal(w))
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order_progress(order)["percent"], 99)

    def test_delay_moves_eta(self):
        t = self.trip(self.pt, self.t_pt1, D(2026, 12, 20))
        services.arrive_loading(t)
        eta = datetime.datetime(2026, 12, 20, 16, 0, tzinfo=datetime.timezone.utc)
        services.load(t, Decimal("25"), eta=eta)
        services.report_delay(t, 40, "Черга на КПП")
        t.refresh_from_db()
        self.assertEqual(t.eta_unloading_at, eta + datetime.timedelta(minutes=40))


class DemoTripsTests(TestCase):
    def test_demo_trips_and_admin(self):
        call_command("load_demo_trips", stdout=StringIO())
        o1042, o1036 = Order.objects.get(number=1042), Order.objects.get(number=1036)
        self.assertEqual(Trip.objects.filter(allocation__order=o1042).count(), 12)
        p = order_progress(o1042)
        self.assertEqual((p["delivered_trips"], p["active_trips"], p["planned_trips"]), (5, 4, 3))
        self.assertEqual(o1036.status, Order.Status.COMPLETED)

        admin = get_user_model().objects.create_superuser("admin@test.example", "s3cret-pass")
        self.client.force_login(admin)
        t = Trip.objects.get(allocation__order__number=1042, seq=1)
        for url in ["/admin/trips/trip/", f"/admin/trips/trip/{t.pk}/change/", "/admin/trips/trip/add/",
                    "/admin/trips/tripevent/", "/admin/orders/order/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        page = self.client.get(f"/admin/trips/trip/{t.pk}/change/").content.decode()
        self.assertIn("зафіксовано", page)
        self.assertIn("Кукурудза 3 клас", page)
