from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from companies.models import Company
from points.models import Point

from . import services
from .models import Allocation, CargoType, Offer, Order


class OrderFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_fleet", stdout=StringIO())
        call_command("load_demo_points", stdout=StringIO())
        cls.customer = Company.objects.get(code="99000101")
        cls.pt = Company.objects.get(code="99000108")
        cls.zl = Company.objects.get(code="99000109")
        cls.kv = Company.objects.get(code="9900011012")
        cls.lp = Point.objects.get(name__startswith="Тік")
        cls.up = Point.objects.get(name__startswith="Зерновий термінал")

    def make_order(self, **kw):
        data = dict(
            customer=self.customer, shipper=self.lp.company, consignee=self.up.company,
            loading_point=self.lp, unloading_point=self.up,
            cargo_type=CargoType.objects.get(name="Кукурудза"), cargo_name="Кукурудза 3 клас",
            cargo_price_per_t=Decimal(8000),  # для зерна ціна обов'язкова (ПС-13)
            total_t=Decimal(300), trip_t=Decimal(25), body="grain",
            date_from="2026-12-16", date_to="2026-12-23",
        )
        data.update(kw)
        order = Order(**data)
        order.full_clean()
        order.save()
        return order

    def offer(self, order, carrier, trips, rate=1900):
        o = Offer(order=order, carrier=carrier, rate=Decimal(rate), trips=trips)
        o.full_clean()
        o.save()
        return o

    def test_number_and_planned_trips(self):
        a, b = self.make_order(), self.make_order(total_t=Decimal(310))
        self.assertEqual(b.number, a.number + 1)
        self.assertEqual(a.planned_trips, 12)
        self.assertEqual(b.planned_trips, 13)  # 310 т: останній рейс неповний

    def test_points_from_shared_catalog(self):
        """Д-1: точка — зі спільного довідника; перевіряємо призначення й що вона працює,
        а не те, чи належить вона відправнику (зерно може лежати на чужому елеваторі)."""
        with self.assertRaises(ValidationError):
            self.make_order(loading_point=self.up)  # у терміналі лише вивантажують
        elevator = Company.objects.get(code="99000103")
        order = self.make_order(shipper=elevator)  # відправник вантажить із чужого току
        self.assertTrue(self.lp.links.filter(company=elevator, source="order").exists())
        self.assertTrue(self.up.links.filter(company=self.customer).exists())
        Point.objects.filter(pk=self.lp.pk).update(is_active=False)
        self.lp.refresh_from_db()
        with self.assertRaises(ValidationError):
            self.make_order()  # точка не працює — у нове замовлення не можна
        order.notes = "збережено"
        order.full_clean()  # наявне замовлення зберігається й далі

    def test_point_notes_in_order(self):
        order = self.make_order(loading_point_note="Ворота 3, контакт Петро", unloading_point_note="Вʼїзд №3")
        order.refresh_from_db()
        self.assertEqual(order.loading_point_note, "Ворота 3, контакт Петро")

    def test_reefer_needs_temperature(self):
        with self.assertRaises(ValidationError):
            self.make_order(body="reefer")

    def test_offers_only_after_publish(self):
        order = self.make_order()
        with self.assertRaises(ValidationError):
            self.offer(order, self.pt, 8)

    def test_split_between_two_carriers(self):
        order = services.publish(self.make_order())
        a1 = services.accept_offer(self.offer(order, self.pt, 8, 1950))
        late = self.offer(order, self.kv, 3)
        a2 = services.accept_offer(self.offer(order, self.zl, 4, 1900))
        order.refresh_from_db()
        self.assertEqual(order.allocated_trips, 12)
        self.assertEqual(order.status, Order.Status.CONTRACTING)
        late.refresh_from_db()
        self.assertEqual(late.status, Offer.Status.REJECTED)
        self.assertEqual(a1.amount, Decimal(1950) * 200)
        self.assertEqual((a1.contract_number, a2.contract_number), (f"{order.number}-1", f"{order.number}-2"))

    def test_partial_accept_and_overbooking(self):
        order = services.publish(self.make_order())
        services.accept_offer(self.offer(order, self.pt, 10), trips=9)
        with self.assertRaises(ValidationError):
            self.offer(order, self.zl, 4)  # вільних лише 3
        self.assertEqual(Order.objects.get(pk=order.pk).free_trips, 3)

    def test_carrier_without_matching_trailer(self):
        order = services.publish(self.make_order(body="tank"))
        with self.assertRaises(ValidationError):
            self.offer(order, self.pt, 2)  # цистерн у перевізника немає

    def test_per_trip_rate_amount(self):
        order = services.publish(self.make_order(rate_unit=Order.RateUnit.PER_TRIP))
        a = services.accept_offer(self.offer(order, self.pt, 12, 48000))
        self.assertEqual(a.amount, Decimal(48000) * 12)

    def test_contract_signing_order(self):
        order = services.publish(self.make_order(total_t=Decimal(50)))
        a = services.accept_offer(self.offer(order, self.pt, 2))
        with self.assertRaises(ValidationError):
            services.sign_contract(a, "carrier")  # перевізник не може першим
        services.sign_contract(a, "customer")
        services.sign_contract(a, "carrier")
        a.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(a.contract_status, Allocation.ContractStatus.SIGNED)
        self.assertEqual(order.status, Order.Status.IN_PROGRESS)


    # --- ставка ПДВ вантажу (хвиля 5) ---
    def test_vat_rate_from_cargo_catalog(self):
        self.assertEqual(CargoType.objects.get(name="Кукурудза").vat_rate, "14")
        self.assertEqual(CargoType.objects.get(name="Борошно").vat_rate, "20")
        o = self.make_order()
        self.assertEqual(o.vat_rate, "14")  # підставилась із довідника
        self.assertEqual(self.make_order(vat_rate="20").vat_rate, "20")  # замовник змінив

    def test_ttn_vat_without_payer_shipper(self):
        shipper = self.lp.company
        Company.objects.filter(pk=shipper.pk).update(is_vat_payer=True, vat_number="123456789012")
        o = self.make_order()
        self.assertEqual(Order.objects.get(pk=o.pk).ttn_vat_rate, "14")
        Company.objects.filter(pk=shipper.pk).update(is_vat_payer=False, vat_number="")
        self.assertEqual(Order.objects.get(pk=o.pk).ttn_vat_rate, "none")


class DemoOrdersTests(TestCase):
    def test_demo_orders_and_admin(self):
        out = StringIO()
        call_command("load_demo_orders", stdout=out)
        call_command("load_demo_orders", stdout=out)
        statuses = dict(Order.objects.values_list("number", "status"))
        self.assertEqual(statuses, {
            1036: "completed", 1042: "in_progress", 1047: "contracting", 1048: "published",
        })
        self.assertEqual(Order.objects.get(number=1042).allocated_trips, 12)
        self.assertEqual(Offer.objects.filter(order__number=1048, status="pending").count(), 3)

        admin = get_user_model().objects.create_superuser("admin@test.example", "s3cret-pass")
        self.client.force_login(admin)
        o = Order.objects.get(number=1042)
        for url in ["/admin/orders/order/", f"/admin/orders/order/{o.pk}/change/", "/admin/orders/order/add/",
                    "/admin/orders/offer/", "/admin/orders/allocation/", "/admin/orders/cargotype/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
