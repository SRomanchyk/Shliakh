"""Карта замовлень для перевізника: мітки, фільтри (КАТОТТГ, радіус, вантаж, кузов), деталі угоди,
збережені пошуки й сповіщення про нові замовлення."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from market import services as market_services
from market.models import SavedSearch
from notifications.models import Notification
from orders.models import CargoType, Order
from points.models import Territory

ZL_LOGIST = "logist@zernolog.example"     # бачить суми
ZL_DISPATCH = "dispatch@zernolog.example"  # диспетчер: бюджет бачить, суми договорів і фінанси — ні
PT = "dispatch@pivdentrans.example"        # сам у компанії — може все; має тентовий причіп
AGRO = "logist@agro-shid.example"          # замовник


def clone(template: Order, **changes) -> Order:
    skip = {"id", "number", "created_at", "updated_at", "status"}
    fields = {f.attname: getattr(template, f.attname) for f in Order._meta.concrete_fields if f.attname not in skip}
    fields.update(changes)
    return Order.objects.create(**fields)


class MarketMapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        out = io.StringIO()
        call_command("load_demo_orders", stdout=out)
        call_command("load_demo_colleagues", stdout=out)
        call_command("load_demo_market", stdout=out)

    def login(self, email):
        self.user = get_user_model().objects.get(email=email)
        self.client.force_login(self.user)

    def get(self, name, *args, **params):
        r = self.client.get(reverse(name, args=args), params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def pins(self, **params):
        return {p["number"]: p for p in self.get("api:market-map", **params)["items"]}

    def oblast(self, name):
        return Territory.objects.get(name=name, category=Territory.Category.OBLAST).pk

    # --- Мітки -----------------------------------------------------------------------------

    def test_demo_has_several_pins_with_prices(self):
        self.login(ZL_LOGIST)
        data = self.get("api:market-map")
        self.assertGreaterEqual(data["count"], 8)
        self.assertFalse(data["truncated"])
        p = next(x for x in data["items"] if x["number"] == 1048)
        priced = [x for x in data["items"] if x["price"] is not None]
        self.assertTrue(priced)
        self.assertIn(1750.0, {x["price"] for x in priced})
        self.assertEqual(set(p), {"id", "number", "point", "lat", "lng", "price", "unit", "cargo", "date_from",
                                  "date_to", "free", "mine"})
        # ZL уже подав пропозицію до №1048 — мітка позначена «моя пропозиція»
        self.assertTrue(p["mine"])

    def test_dispatcher_sees_budget_but_not_finances(self):
        """Рішення 29.12.2026 (хвиля 2): бюджет замовлення диспетчер бачить у списку, деталях і на мітках —
        щоб запропонувати ставку; «Фінанси» й рахунки — і далі ні."""
        self.login(ZL_DISPATCH)
        data = self.get("api:market-map")
        self.assertIn(1750.0, {p["price"] for p in data["items"]})
        listed = {o["number"]: o for o in self.get("api:market", limit=100)["results"]}
        order = Order.objects.filter(number__in=listed, budget_rate__isnull=False).first()
        self.assertEqual(Decimal(str(listed[order.number]["budget_rate"])), order.budget_rate)
        self.assertEqual(Decimal(str(self.get("api:market-detail", order.pk)["budget_rate"])), order.budget_rate)
        self.assertEqual(self.client.get(reverse("api:finance")).status_code, 403)

    def test_only_my_bodies(self):
        """Тентові замовлення бачить лише перевізник із тентовим причепом."""
        self.login(ZL_LOGIST)
        self.assertEqual(self.pins(body="tent"), {})
        self.login(PT)
        tent = self.pins(body="tent")
        self.assertEqual(len(tent), 1)
        self.assertTrue(all(Order.objects.get(number=n).body == "tent" for n in tent))

    # --- Фільтри ---------------------------------------------------------------------------

    def test_loading_oblast_and_settlement(self):
        self.login(ZL_LOGIST)
        dnipro = self.pins(load_area=self.oblast("Дніпропетровська"))
        self.assertEqual(len(dnipro), 3)
        for n in dnipro:
            self.assertEqual(Order.objects.get(number=n).loading_point.settlement.oblast.name, "Дніпропетровська")
        city = Territory.objects.get(name="Павлоград", category=Territory.Category.CITY)
        self.assertEqual(len(self.pins(load_area=city.pk)), 1)
        hromada = city.parent
        self.assertEqual(len(self.pins(load_area=hromada.pk)), 1)

    def test_unloading_oblast(self):
        self.login(ZL_LOGIST)
        kyiv_oblast = self.pins(unload_area=Territory.objects.get(name="Київ").pk)
        self.assertTrue(kyiv_oblast)
        for n in kyiv_oblast:
            self.assertEqual(Order.objects.get(number=n).unloading_point.name, "Столичний млин, приймання зерна")
        odesa = self.pins(unload_area=self.oblast("Одеська"))
        self.assertTrue(all(Order.objects.get(number=n).unloading_point.settlement.oblast.name == "Одеська"
                            for n in odesa))

    def test_radius_from_center(self):
        self.login(ZL_LOGIST)
        near = self.pins(lat="48.4647", lng="35.0462", radius_km="50")  # центр Дніпра
        names = {Order.objects.get(number=n).loading_point.name for n in near}
        self.assertEqual(names, {"Дніпровський елеватор", "Кам'янський КХП"})
        wider = self.pins(lat="48.4647", lng="35.0462", radius_km="80")
        self.assertIn("Склад «Павлоград-Агро»", {Order.objects.get(number=n).loading_point.name for n in wider})
        # Без центру радіус ігнорується; неправильні значення не ламають запит
        self.assertEqual(len(self.pins(radius_km="10")), len(self.pins()))
        self.assertEqual(len(self.pins(lat="abc", lng="35", radius_km="10")), len(self.pins()))

    def test_radius_from_settlement_without_map_click(self):
        """Обрав населений пункт і радіус — центр радіуса в центрі пункту (координати з OSM)."""
        self.login(ZL_LOGIST)
        dnipro = Territory.objects.get(name="Дніпро", category=Territory.Category.CITY)
        # Без координат радіус ігнорується: діє «завантаження в межах пункту»
        only_city = self.pins(load_area=dnipro.pk, radius_km="50")
        self.assertEqual({Order.objects.get(number=n).loading_point.name for n in only_city}, {"Дніпровський елеватор"})
        self.assertIsNone(self.get("api:market-map", load_area=dnipro.pk, radius_km="50")["center"])
        Territory.objects.filter(pk=dnipro.pk).update(lat=Decimal("48.4647"), lng=Decimal("35.0462"),
                                                      coords_source="osm_place")
        data = self.get("api:market-map", load_area=dnipro.pk, radius_km="50")
        names = {Order.objects.get(number=p["number"]).loading_point.name for p in data["items"]}
        self.assertEqual(names, {"Дніпровський елеватор", "Кам'янський КХП"})  # і сусіднє місто
        self.assertEqual(data["center"], {"lat": 48.4647, "lng": 35.0462, "radius_km": 50.0, "from_area": True,
                                          "label": "м. Дніпро"})
        # Явний центр (карта, моє місце) — load_area знову фільтр «лежить у»
        self.assertEqual(set(self.pins(load_area=dnipro.pk, radius_km="50", lat="48.5", lng="35.0")), set(only_city))
        # Збережений пошук описує центр назвою
        s = self.client.post(reverse("api:market-searches"),
                             {"params": {"load_area": str(dnipro.pk), "radius_km": "50"}},
                             content_type="application/json").json()
        self.assertIn("до 50 км від м. Дніпро", s["summary"])
        self.assertTrue(s["center"]["from_area"])
        # Координати віддає й довідник КАТОТТГ — кабінет знає, чи можна брати пункт центром
        found = self.get("api:territories", q="Дніпро")
        self.assertEqual(next(t for t in found if t["id"] == dnipro.pk)["lat"], 48.4647)

    def test_cargo_and_dates(self):
        self.login(ZL_LOGIST)
        wheat = CargoType.objects.get(name="Пшениця")
        got = self.pins(cargo_type=wheat.pk)
        self.assertTrue(got)
        self.assertTrue(all(Order.objects.get(number=n).cargo_type_id == wheat.pk for n in got))
        far = (timezone.localdate() + datetime.timedelta(days=400)).isoformat()
        self.assertEqual(self.pins(date_from=far), {})

    def test_list_and_map_agree(self):
        self.login(ZL_LOGIST)
        params = {"load_area": self.oblast("Полтавська")}
        listed = {o["number"] for o in self.get("api:market", **params)}
        self.assertEqual(listed, set(self.pins(**params)))
        self.assertTrue(listed)

    def test_map_query_count_flat(self):
        self.login(ZL_LOGIST)
        with CaptureQueriesContext(connection) as before:
            self.get("api:market-map")
        template = Order.objects.get(number=1048)
        for _ in range(40):
            clone(template, status=Order.Status.PUBLISHED)
        with CaptureQueriesContext(connection) as after:
            data = self.get("api:market-map")
        self.assertGreaterEqual(data["count"], 48)
        self.assertEqual(len(before.captured_queries), len(after.captured_queries))

    # --- Деталі угоди ----------------------------------------------------------------------

    def test_detail(self):
        self.login(ZL_LOGIST)
        order = Order.objects.get(number=1048)
        d = self.get("api:market-detail", order.pk)
        self.assertEqual(d["number"], 1048)
        self.assertGreater(d["straight_km"], 300)
        self.assertIn("google.com/maps/dir/", d["route_url"])
        self.assertIn("entrance_note", d["loading_info"])
        self.assertIn("orders_completed", d["customer_info"])
        self.assertEqual(d["free_trips"], order.planned_trips)
        self.assertTrue(d["my_offers"])

    def test_detail_only_open_orders(self):
        self.login(ZL_LOGIST)
        done = Order.objects.get(number=1036)  # виконане
        r = self.client.get(reverse("api:market-detail", args=[done.pk]))
        self.assertEqual(r.status_code, 404)
        self.login(AGRO)  # замовник не бачить ринок (власні замовлення там не показуються)
        r = self.client.get(reverse("api:market-detail", args=[Order.objects.get(number=1048).pk]))
        self.assertEqual(r.status_code, 404)

    # --- Збережені пошуки й сповіщення -----------------------------------------------------

    def save_search(self, params, **extra):
        r = self.client.post(reverse("api:market-searches"), {"params": params, **extra}, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content[:300])
        return r.json()

    def publish_copy(self, **changes):
        """Нове замовлення як демо-замовлення з Миргорода (Полтавська обл., бюджет 1750 грн/т),
        опубліковане через кабінет замовника."""
        template = Order.objects.filter(loading_point__name="Миргородський елеватор").order_by("id").first()
        order = clone(template, status=Order.Status.DRAFT, **changes)
        self.login(AGRO)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("api:order-publish", args=[order.pk]))
        self.assertEqual(r.status_code, 200, r.content[:300])
        return order

    def test_search_crud(self):
        self.login(ZL_LOGIST)
        poltava = self.oblast("Полтавська")
        s = self.save_search({"load_area": str(poltava), "radius_km": "", "junk": "x"}, name="Полтавщина")
        self.assertEqual(s["params"], {"load_area": str(poltava)})
        self.assertIn("Полтавська обл.", s["summary"])
        self.assertGreater(s["open_now"], 0)
        self.assertEqual([x["name"] for x in self.get("api:market-searches")], ["Полтавщина"])
        # Чужий пошук не видно й не видалити
        self.login(ZL_DISPATCH)
        self.assertEqual(self.get("api:market-searches"), [])
        r = self.client.delete(reverse("api:market-search", args=[s["id"]]))
        self.assertEqual(r.status_code, 404)
        self.login(ZL_LOGIST)
        r = self.client.patch(reverse("api:market-search", args=[s["id"]]), {"notify": False},
                              content_type="application/json")
        self.assertFalse(r.json()["notify"])
        r = self.client.delete(reverse("api:market-search", args=[s["id"]]))
        self.assertEqual(r.status_code, 204)
        self.assertFalse(SavedSearch.objects.exists())

    def test_customer_cannot_save_search(self):
        self.login(AGRO)
        r = self.client.post(reverse("api:market-searches"), {"params": {}}, content_type="application/json")
        self.assertEqual(r.status_code, 403)

    def test_new_matching_order_notifies_owner(self):
        self.login(ZL_LOGIST)
        self.save_search({"load_area": str(self.oblast("Полтавська"))}, name="Полтавщина")
        self.login(ZL_DISPATCH)
        self.save_search({"load_area": str(self.oblast("Дніпропетровська"))}, name="Дніпро")
        order = self.publish_copy()
        logist = get_user_model().objects.get(email=ZL_LOGIST)
        n = Notification.objects.get(kind=Notification.Kind.MARKET_MATCH)
        self.assertEqual(n.user, logist)
        self.assertIn(f"№{order.number}", n.text)
        self.assertIn("бюджет", n.text)
        self.assertEqual(n.link, f"/cabinet/market?order={order.pk}")

    def test_dispatcher_notification_with_budget(self):
        self.login(ZL_DISPATCH)
        self.save_search({}, name="Усе")
        self.publish_copy()
        n = Notification.objects.get(kind=Notification.Kind.MARKET_MATCH)
        self.assertIn("бюджет", n.text)

    def test_throttle_and_digest(self):
        self.login(ZL_LOGIST)
        s = self.save_search({}, name="Усе")
        self.publish_copy()
        self.publish_copy()
        self.publish_copy()
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.MARKET_MATCH).count(), 1)
        search = SavedSearch.objects.get(pk=s["id"])
        self.assertEqual(search.pending, 2)
        # Година ще не минула — зведення не йде
        self.assertEqual(market_services.send_digest(), 0)
        SavedSearch.objects.filter(pk=search.pk).update(last_notified_at=timezone.now() - datetime.timedelta(hours=2))
        call_command("market_digest", stdout=io.StringIO())
        self.assertEqual(Notification.objects.filter(kind=Notification.Kind.MARKET_MATCH).count(), 2)
        self.assertEqual(SavedSearch.objects.get(pk=search.pk).pending, 0)

    def test_switched_off_or_unsuitable_search_silent(self):
        self.login(ZL_LOGIST)
        self.save_search({"load_area": str(self.oblast("Одеська"))}, name="Одеса")
        self.save_search({}, name="Вимкнено", notify=False)
        self.publish_copy()
        self.publish_copy(body="tent", trip_t=Decimal(22))  # тентів у ZL немає
        self.assertFalse(Notification.objects.filter(kind=Notification.Kind.MARKET_MATCH).exists())
