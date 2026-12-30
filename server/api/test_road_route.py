"""Маршрут дорогами (OpenRouteService, рішення 29.12.2026): у деталях замовлення на карті, у відстані
опублікованого замовлення; збережений маршрут не запитується вдруге; без сервісу — лише по прямій."""

import io
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from integrations import IntegrationError
from integrations.routing import OpenRouteService, RouteResult, StubRouter, thin
from orders.models import Order
from points.models import Route

from .test_market_map import AGRO, ZL_LOGIST, clone


class FakeRouter:
    def __init__(self, km=612.4):
        self.km = km
        self.calls = 0

    def route(self, a, b):
        self.calls += 1
        return RouteResult(km=self.km, path=[list(a), [49.0, 33.0], list(b)], provider="fake")


class BrokenRouter:
    def route(self, a, b):
        raise IntegrationError("Сервіс маршрутів недоступний.")


class RoadRouteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        out = io.StringIO()
        call_command("load_demo_orders", stdout=out)
        call_command("load_demo_colleagues", stdout=out)
        call_command("load_demo_market", stdout=out)

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def detail(self, order):
        r = self.client.get(reverse("api:market-detail", args=[order.pk]))
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def market_order(self):
        return Order.objects.filter(status=Order.Status.PUBLISHED).order_by("id").first()

    def test_without_service_only_straight_line(self):
        self.login(ZL_LOGIST)
        data = self.detail(self.market_order())
        self.assertIsNone(data["road_km"])
        self.assertEqual(data["road_path"], [])
        self.assertGreater(data["straight_km"], 0)
        self.assertFalse(Route.objects.exists())

    def test_route_fetched_once_and_reused(self):
        self.login(ZL_LOGIST)
        order = self.market_order()
        fake = FakeRouter()
        with mock.patch("points.routes.get_router", return_value=fake):
            first = self.detail(order)
            second = self.detail(order)
        self.assertEqual(first["road_km"], 612.4)
        self.assertEqual(len(first["road_path"]), 3)
        self.assertEqual(second["road_km"], 612.4)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(Route.objects.count(), 1)

    def test_moved_point_recalculates(self):
        self.login(ZL_LOGIST)
        order = self.market_order()
        fake = FakeRouter()
        with mock.patch("points.routes.get_router", return_value=fake):
            self.detail(order)
            lp = order.loading_point
            lp.lat += 1
            lp.save(update_fields=["lat"])
            fake.km = 700.0
            data = self.detail(order)
        self.assertEqual(fake.calls, 2)
        self.assertEqual(data["road_km"], 700.0)
        self.assertEqual(Route.objects.count(), 1)

    def test_service_failure_falls_back(self):
        self.login(ZL_LOGIST)
        with mock.patch("points.routes.get_router", return_value=BrokenRouter()):
            data = self.detail(self.market_order())
        self.assertIsNone(data["road_km"])
        self.assertFalse(Route.objects.exists())

    def publish_copy(self, **changes):
        template = Order.objects.filter(loading_point__name="Миргородський елеватор").order_by("id").first()
        order = clone(template, status=Order.Status.DRAFT, **changes)
        self.login(AGRO)
        r = self.client.post(reverse("api:order-publish", args=[order.pk]))
        self.assertEqual(r.status_code, 200, r.content[:300])
        order.refresh_from_db()
        return order

    def test_publish_fills_empty_distance(self):
        with mock.patch("points.routes.get_router", return_value=FakeRouter(km=301.6)):
            order = self.publish_copy(distance_km=None)
        self.assertEqual(order.distance_km, 302)

    def test_publish_keeps_customer_distance(self):
        fake = FakeRouter()
        with mock.patch("points.routes.get_router", return_value=fake):
            order = self.publish_copy(distance_km=333)
        self.assertEqual(order.distance_km, 333)
        self.assertEqual(fake.calls, 0)

    def test_publish_survives_service_failure(self):
        with mock.patch("points.routes.get_router", return_value=BrokenRouter()):
            order = self.publish_copy(distance_km=None)
        self.assertEqual(order.status, Order.Status.PUBLISHED)
        self.assertIsNone(order.distance_km)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class OpenRouteServiceTests(SimpleTestCase):
    def test_tests_never_use_real_service(self):
        from integrations.routing import get_router
        with override_settings(ORS_API_KEY="k"):
            self.assertIsInstance(get_router(), StubRouter)

    @override_settings(ORS_API_KEY="secret-key")
    def test_parses_geojson_and_sends_lng_lat(self):
        answer = {"features": [{"properties": {"summary": {"distance": 612_345.6}},
                                "geometry": {"coordinates": [[30.5, 50.4], [32.0, 49.8, 120.0], [34.55, 49.59]]}}]}
        with mock.patch("urllib.request.urlopen", return_value=_Resp(json.dumps(answer).encode())) as m:
            res = OpenRouteService().route((50.4, 30.5), (49.59, 34.55))
        req = m.call_args.args[0]
        self.assertEqual(json.loads(req.data)["coordinates"], [[30.5, 50.4], [34.55, 49.59]])
        self.assertEqual(req.get_header("Authorization"), "secret-key")
        self.assertTrue(req.full_url.startswith("https://api.heigit.org/openrouteservice/v2/directions/driving-hgv"))
        self.assertEqual(res.km, 612.3)
        self.assertEqual(res.path, [[50.4, 30.5], [49.8, 32.0], [49.59, 34.55]])

    @override_settings(ORS_API_KEY="secret-key")
    def test_bad_answer_is_integration_error(self):
        with mock.patch("urllib.request.urlopen", return_value=_Resp(b'{"features": []}')):
            with self.assertRaises(IntegrationError):
                OpenRouteService().route((50.4, 30.5), (49.59, 34.55))

    def test_thin_keeps_ends(self):
        path = [[i, i] for i in range(1000)]
        short = thin(path, 50)
        self.assertEqual(len(short), 50)
        self.assertEqual(short[0], [0, 0])
        self.assertEqual(short[-1], [999, 999])
