"""Великі списки: сторінки (?limit=&offset=), фільтри й пошук на сервері, підсумки фінансів по всіх
рядках і незмінна кількість запитів до бази, хоч рейсів 30, хоч 90 (немає N+1)."""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from notifications.models import Notification
from orders.models import Order
from trips.models import Trip

from . import access, bulk

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник 1042 (Південьтранс-Агро) — йому й додаються рейси
ZL = "dispatch@zernolog.example"         # перевізник; бачить ринок (1048)
NYVA = "agronom@nyva.example"            # відправник


def add_volume(trips):
    with override_settings(DEBUG=True):
        call_command("load_demo_volume", trips=trips, stdout=io.StringIO())


def clone_published(template: Order, n: int):
    """Ще n опублікованих замовлень для ринку — копії зразка без частин і пропозицій."""
    skip = {"id", "number", "created_at", "updated_at"}
    fields = [f.attname for f in Order._meta.concrete_fields if f.attname not in skip]
    for _ in range(n):
        Order.objects.create(**{f: getattr(template, f) for f in fields})


@override_settings(PLATFORM_COMMISSION_PERCENT="3")
class LargeListTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=io.StringIO())
        add_volume(30)

    def login(self, email):
        self.user = get_user_model().objects.get(email=email)
        self.client.force_login(self.user)

    def get(self, name, **params):
        r = self.client.get(reverse(name), params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def queries(self, name, **params):
        with CaptureQueriesContext(connection) as ctx:
            self.get(name, **params)
        return len(ctx.captured_queries)

    # --- Сторінки й сумісність ------------------------------------------------------------

    def test_without_limit_still_array(self):
        self.login(AGRO)
        data = self.get("api:trip-list")
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), access.trips(self.user).count())
        self.assertIsInstance(self.get("api:order-list"), list)
        self.assertIsInstance(self.get("api:market"), list)
        self.assertIsInstance(self.get("api:counterparties"), list)

    def test_page_envelope_and_counts(self):
        self.login(AGRO)
        total = access.trips(self.user).count()
        page = self.get("api:trip-list", limit=10, offset=0)
        self.assertEqual(page["count"], total)
        self.assertEqual(len(page["results"]), 10)
        self.assertEqual(sum(page["status_counts"].values()), total)
        # Вкладки рахуються без фільтра статусу, але з пошуком
        delivered = self.get("api:trip-list", limit=10, status="delivered")
        self.assertEqual(delivered["count"], page["status_counts"]["delivered"])
        self.assertEqual(delivered["status_counts"], page["status_counts"])

    def test_max_page_size_200(self):
        add_volume(220)
        self.login(AGRO)
        page = self.get("api:trip-list", limit=1000)
        self.assertEqual(page["limit"], 200)
        self.assertEqual(len(page["results"]), 200)

    def test_pages_are_stable_and_complete(self):
        self.login(AGRO)
        seen = []
        for offset in range(0, 100, 7):
            seen += [t["id"] for t in self.get("api:trip-list", limit=7, offset=offset)["results"]]
        all_ids = list(access.trips(self.user).values_list("id", flat=True))
        self.assertEqual(len(seen), len(set(seen)), "рядок повторився на іншій сторінці")
        self.assertEqual(set(seen), set(all_ids))
        eta = [t["id"] for o in range(0, 100, 9) for t in self.get("api:trip-list", limit=9, offset=o, sort="eta")["results"]]
        self.assertEqual(sorted(eta), sorted(all_ids))

    # --- Фільтри й пошук ------------------------------------------------------------------

    def test_trip_filters(self):
        self.login(AGRO)
        t = Trip.objects.select_related("tractor", "allocation__order").filter(status="delivered").first()
        by_ttn = self.get("api:trip-list", limit=50, q=t.ttn_number)["results"]
        self.assertEqual([r["id"] for r in by_ttn], [t.id])
        # Номер машини кирилицею знаходить записаний латиницею і навпаки
        cyr = t.tractor.plate.translate(str.maketrans("ABEIKMHOPCTX", "АВЕІКМНОРСТХ"))
        ids = {r["id"] for r in self.get("api:trip-list", limit=200, q=cyr.lower())["results"]}
        self.assertIn(t.id, ids)
        by_order = self.get("api:trip-list", limit=200, q=str(t.allocation.order.number))["results"]
        self.assertTrue(by_order and all(r["order"]["number"] == t.allocation.order.number for r in by_order))
        day = t.date.isoformat()
        dated = self.get("api:trip-list", limit=200, date_from=day, date_to=day)["results"]
        self.assertTrue(dated and all(r["date"] == day for r in dated))
        bad = self.get("api:trip-list", limit=5, date_from="2027-02-30")  # неіснуюча дата не ламає список
        self.assertEqual(bad["count"], access.trips(self.user).count())

    def test_role_filter(self):
        self.login(NYVA)
        own = self.get("api:trip-list", limit=200, role="shipper")
        # «Рейси» відправника — машини, що ще не виїхали від нього; решта — в історії «Відвантажено»
        mine = Trip.objects.filter(allocation__order__shipper__memberships__user=self.user)
        self.assertEqual(own["count"], mine.filter(departed_loading_at__isnull=True).count())
        shipped = self.get("api:trip-list", limit=200, scope="shipped")
        self.assertEqual(shipped["count"], mine.filter(departed_loading_at__isnull=False).count())
        self.assertEqual(self.get("api:trip-list", limit=5, role="carrier")["count"], 0)
        self.assertEqual(self.get("api:order-list", limit=5, role="carrier")["count"], 0)

    def test_order_filters(self):
        self.login(AGRO)
        page = self.get("api:order-list", limit=5, status="in_progress")
        self.assertTrue(all(o["status"] == "in_progress" for o in page["results"]))
        self.assertEqual(page["count"], page["status_counts"]["in_progress"])
        found = self.get("api:order-list", limit=5, q="1042")["results"]
        self.assertEqual([o["number"] for o in found], [1042])

    def test_bulk_roles_match_access(self):
        """Ролі, пораховані пачкою для сторінки, — ті самі, що й access.roles_in_order."""
        from django.db.models import prefetch_related_objects
        for email in (AGRO, PT, ZL, NYVA):
            user = get_user_model().objects.get(email=email)
            orders = list(access.orders(user))
            expected = {o.id: access.roles_in_order(user, o) for o in orders}
            user = get_user_model().objects.get(email=email)  # чиста пам'ять
            prefetch_related_objects(orders, bulk.ALLOCATIONS)
            bulk.warm_order_roles(user, orders)
            self.assertEqual({o.id: user._shliakh_order_roles[o.id] for o in orders}, expected, email)

    # --- Фінанси --------------------------------------------------------------------------

    def test_finance_totals_over_all_rows(self):
        self.login(AGRO)
        full = self.get("api:finance")["customer"]
        page = self.get("api:finance", side="customer", limit=5)
        self.assertIsNone(page["carrier"])
        sec = page["customer"]
        self.assertEqual(len(sec["rows"]), 5)
        self.assertEqual(sec["count"], len(full["rows"]))
        self.assertEqual(sec["totals"], full["totals"])
        self.assertEqual(sum(sec["counts"].values()), len(full["rows"]))
        # Вкладка стану оплати звужує рядки, але не підсумки
        paid = self.get("api:finance", side="customer", limit=200, pay="paid")["customer"]
        self.assertTrue(paid["rows"] and all(r["status"] == "paid" for r in paid["rows"]))
        self.assertEqual(paid["count"], sec["counts"]["paid"])
        self.assertEqual(paid["totals"], full["totals"])
        expected = sum((Decimal(str(r["total"])) for r in full["rows"] if r["status"] == "paid"), Decimal(0))
        self.assertEqual(Decimal(str(sec["totals"]["paid"])), expected)

    # --- Кількість запитів не росте з кількістю рядків -----------------------------------

    def assert_flat(self, email, name, grow, **params):
        self.login(email)
        self.queries(name, **params)  # прогрів (сесія, кеш типів)
        before = self.queries(name, **params)
        grow()
        after = self.queries(name, **params)
        self.assertEqual(before, after, f"{name} {params}: {before} → {after} запитів")
        return after

    def test_trips_queries_flat(self):
        n = self.assert_flat(AGRO, "api:trip-list", lambda: add_volume(60), limit=200)
        self.assertLessEqual(n, 12)
        self.assert_flat(PT, "api:trip-list", lambda: add_volume(60))  # і без сторінок (масив)

    def test_orders_queries_flat(self):
        n = self.assert_flat(AGRO, "api:order-list", lambda: add_volume(90), limit=200)
        self.assertLessEqual(n, 12)

    def test_finance_queries_flat(self):
        self.assert_flat(AGRO, "api:finance", lambda: add_volume(60), side="customer", limit=50)
        self.assert_flat(PT, "api:finance", lambda: add_volume(60))

    def test_market_queries_flat(self):
        n = self.assert_flat(ZL, "api:market", lambda: clone_published(Order.objects.get(number=1048), 20), limit=50)
        self.assertLessEqual(n, 14)

    def test_counterparties_queries_flat(self):
        self.assert_flat(AGRO, "api:counterparties", lambda: add_volume(60))

    # --- Сповіщення й контрагенти ---------------------------------------------------------

    def test_notifications_pages(self):
        self.login(AGRO)
        company = access.membership(self.user).company
        Notification.objects.bulk_create(
            Notification(user=self.user, company=company, kind="trip_progress", text=f"№{i}") for i in range(70)
        )
        self.assertEqual(len(self.get("api:notifications")["items"]), 50)  # дзвіночок — як раніше
        total = Notification.objects.filter(user=self.user).count()
        p2 = self.get("api:notifications", limit=50, offset=50)
        self.assertEqual(p2["count"], total)
        self.assertEqual(len(p2["items"]), total - 50)
        unread = self.get("api:notifications", limit=5, unread=1)
        self.assertEqual(unread["count"], unread["unread"])

    def test_counterparties_server_filters(self):
        self.login(AGRO)
        allc = self.get("api:counterparties")
        carriers = self.get("api:counterparties", limit=50, role="carrier")
        self.assertEqual(carriers["count"], sum(1 for c in allc if any(r["code"] == "carrier" for r in c["roles"])))
        self.assertEqual(carriers["role_counts"]["carrier"], carriers["count"])
        self.assertEqual(carriers["role_counts"]["all"], len(allc))
        name = allc[0]["title"].split("«")[-1].strip("»")[:5]
        found = self.get("api:counterparties", limit=50, q=name)["results"]
        self.assertIn(allc[0]["id"], [c["id"] for c in found])


class DemoVolumeCommandTests(TestCase):
    def test_refuses_without_debug(self):
        with override_settings(DEBUG=False), self.assertRaises(CommandError):
            call_command("load_demo_volume", trips=10, stdout=io.StringIO())
