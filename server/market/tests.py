"""Демо-млин «Столичний млин» з двома потоками черги й замовленням на борошно (хвиля 4)."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from companies.models import Company
from orders.models import Order
from points.models import Point
from queues import services as queue_services

PT = "dispatch@pivdentrans.example"      # перевізник з тентовим причепом
MLYN = "lab@stolychnyi-mlyn.example"     # млин: відправник борошна й одержувач зерна


class DemoMillTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        out = io.StringIO()
        call_command("load_demo_orders", stdout=out)
        call_command("load_demo_market", stdout=out)
        cls.mill = Point.objects.get(name="Столичний млин, Київ")

    def flour(self) -> Order:
        return Order.objects.get(cargo_type__name="Борошно", loading_point=self.mill)

    def test_mill_has_two_queue_flows(self):
        self.assertEqual(self.mill.use, Point.Use.BOTH)
        self.assertTrue(self.mill.for_loading and self.mill.for_unloading)
        intake = queue_services.flow(self.mill, "unloading")   # Приймання — зерно
        shipping = queue_services.flow(self.mill, "loading")   # Відвантаження — борошно
        self.assertEqual((intake.queue_mode, shipping.queue_mode), ("slots", "live"))
        self.assertNotEqual(intake.throughput_per_hour, shipping.throughput_per_hour)
        self.assertEqual(shipping.schedule["mon"], [["09:00", "17:00"]])
        self.assertTrue(queue_services.flow_enabled(self.mill, "loading"))
        self.assertTrue(queue_services.flow_enabled(self.mill, "unloading"))
        # зерно на млин як і раніше їде (№1047)
        self.assertEqual(Order.objects.get(number=1047).unloading_point, self.mill)
        company = Company.objects.get(code="99000106")
        self.assertTrue(company.is_shipper and company.is_consignee)

    def test_flour_order_from_mill(self):
        o = self.flour()
        self.assertEqual(o.body, "tent")
        self.assertEqual(o.shipper.code, "99000106")
        self.assertEqual(o.status, Order.Status.IN_PROGRESS)  # розподілено й підписано
        self.assertEqual(o.allocations.get().carrier.code, "99000108")
        # не на ринку (вільних рейсів немає), але видно млину й перевізнику
        self.client.force_login(get_user_model().objects.get(email=PT))
        market = self.client.get(reverse("api:market"), {"limit": 100}).json()
        rows = market["results"] if isinstance(market, dict) else market
        self.assertNotIn(o.number, {r["number"] for r in rows})
        self.assertEqual(self.client.get(reverse("api:order-detail", args=[o.pk])).status_code, 200)
        self.client.force_login(get_user_model().objects.get(email=MLYN))
        detail = self.client.get(reverse("api:order-detail", args=[o.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertIn("shipper", detail.json()["my_roles"])

    def test_rerun_is_idempotent(self):
        call_command("load_demo_points", stdout=io.StringIO())
        call_command("load_demo_market", stdout=io.StringIO())
        self.assertEqual(Point.objects.filter(name__startswith="Столичний млин").count(), 1)
        self.assertEqual(Order.objects.filter(cargo_type__name="Борошно", loading_point=self.mill).count(), 1)
