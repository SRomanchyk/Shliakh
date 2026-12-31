"""Права за посадами (docs/roles-draft.md, погоджено Сергієм 28.12.2026): сервер перевіряє кожну дію,
диспетчер не бачить сум, логіст підписує лише з правом підпису, компанія з однієї людини може все,
реквізити змінює лише адміністратор, і колеги дізнаються про зміну."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from companies import roles
from companies.models import Membership
from notifications.models import Notification
from orders.models import CargoType, Offer, Order
from points.models import Point
from trips.models import Trip

User = get_user_model()
P = Membership.Position

AGRO = "logist@agro-shid.example"        # замовник; логіст і адміністратор
ZL = "dispatch@zernolog.example"         # перевізник рейсу 1042/09; диспетчер і адміністратор
DK = "dispatch@dnipro-cargo.example"     # перевізник; диспетчер — єдиний працівник компанії


class RolesBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=9)
        cls.agro = Membership.objects.get(user__email=AGRO).company
        cls.zl = Membership.objects.get(user__email=ZL).company
        # Колеги: тепер ні Агро-Схід, ні Зерно-Логістик — не «компанія з однієї людини»
        cls.agro_director = cls.colleague("director@agro-shid.example", cls.agro, P.DIRECTOR)
        cls.agro_accountant = cls.colleague("buh@agro-shid.example", cls.agro, P.ACCOUNTANT)
        cls.agro_dispatcher = cls.colleague("dispatch2@agro-shid.example", cls.agro, P.DISPATCHER)
        cls.zl_director = cls.colleague("director@zernolog.example", cls.zl, P.DIRECTOR)
        cls.zl_accountant = cls.colleague("buh@zernolog.example", cls.zl, P.ACCOUNTANT)
        cls.zl_logist = cls.colleague("logist@zernolog.example", cls.zl, P.LOGIST)

    @staticmethod
    def colleague(email, company, position):
        user = User.objects.create_user(email=email, password="x", first_name="Колега")
        Membership.objects.create(user=user, company=company, position=position)
        return user

    def login(self, who):
        self.client.force_login(who if isinstance(who, User) else User.objects.get(email=who))

    def get(self, name, *args, **params):
        return self.client.get(reverse(f"api:{name}", args=args), params)

    def post(self, name, data=None, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    def me(self):
        return self.get("me").json()["memberships"][0]


class RulesTests(RolesBase):
    def test_table(self):
        """Таблиця з docs/roles-draft.md для компанії з кількох людей."""
        m = lambda email: Membership.objects.get(user__email=email)  # noqa: E731
        director, logist = m("director@zernolog.example"), m("logist@zernolog.example")
        dispatcher, accountant = m(ZL), m("buh@zernolog.example")
        expect = {
            roles.ORDERS: (True, True, False, False),
            roles.OFFERS: (True, True, True, False),
            roles.DECIDE: (True, True, False, False),
            roles.SIGN: (True, False, False, False),
            roles.REVIEW: (True, True, False, False),
            roles.TRIPS: (True, True, True, False),
            roles.TRIP_CANCEL: (True, True, False, False),
            roles.MONEY: (True, True, False, True),
            roles.RESERVE: (True, False, False, True),
            roles.FLEET: (True, True, True, False),
            roles.POINTS: (True, True, True, False),
            roles.DOCUMENTS: (True, True, False, True),
            roles.REQUISITES: (False, False, True, False),  # адміністратор — диспетчер ZL
            roles.TEAM: (False, False, True, False),
        }
        for action, row in expect.items():
            got = tuple(roles.allowed(x, action) for x in (director, logist, dispatcher, accountant))
            self.assertEqual(got, row, action)
        logist.can_sign = True
        self.assertTrue(roles.allowed(logist, roles.SIGN))

    def test_me_permissions(self):
        self.login(ZL)
        me = self.me()
        self.assertFalse(me["solo"])
        self.assertFalse(me["permissions"]["money"])
        self.assertTrue(me["permissions"]["offers"])
        self.assertFalse(me["permissions"]["sign"])
        self.assertIn("can_sign", me)


class SoloCompanyTests(RolesBase):
    def test_one_person_can_do_everything(self):
        """Дніпро-Карго: один працівник — диспетчер, але може все: суми, підпис, резерв, реквізити."""
        self.login(DK)
        me = self.me()
        self.assertTrue(me["solo"])
        self.assertTrue(all(me["permissions"].values()), me["permissions"])
        self.assertEqual(self.get("finance").status_code, 200)
        r = self.post("company-update", {"phone": "+380501112233"}, me["company"]["id"])
        self.assertEqual(r.status_code, 200, r.content)

    def test_disabled_colleague_does_not_count(self):
        """Вимкнений доступ колеги — у компанії знову одна працююча людина."""
        Membership.objects.filter(company=self.zl).exclude(user__email=ZL).update(is_active=False)
        self.login(ZL)
        self.assertTrue(self.me()["solo"])
        self.assertEqual(self.get("finance").status_code, 200)


class DispatcherMoneyTests(RolesBase):
    """Диспетчер перевізника бачить рейси, карту, документи, але не суми."""

    def test_trip_list_and_card_without_sums(self):
        self.login(ZL)
        rows = self.get("trip-list").json()
        self.assertIn(self.trip.id, [r["id"] for r in rows])
        for row in rows:
            for key in ("rate", "amount", "freight"):
                self.assertNotIn(key, row)
        card = self.get("trip-detail", self.trip.id).json()
        self.assertIsNone(card["idle"]["loading"]["rate"])
        self.assertIsNone(card["idle"]["unloading"]["rate"])
        self.assertIsNone(card["idle"]["amount"])
        self.assertIsNone(card["idle"]["loading"]["amount"])
        # керівник тієї ж компанії суми бачить
        self.login(self.zl_director)
        card = self.get("trip-detail", self.trip.id).json()
        self.assertIsNotNone(card["idle"]["loading"]["rate"])

    def test_order_card_and_contract_without_sums(self):
        order = self.trip.allocation.order
        self.login(ZL)
        data = self.get("order-detail", order.id).json()
        mine = [a for a in data["allocations"] if a["id"] == self.trip.allocation_id][0]
        self.assertIsNone(mine["rate"])
        self.assertIsNone(mine["amount"])
        self.assertIsNone(data["loading_idle_rate"])
        self.assertIsNone(data["unloading_idle_rate"])
        for offer in data["offers"]:
            if offer["status"] == Offer.Status.ACCEPTED:
                self.assertIsNone(offer["rate"])
        doc = self.get("allocation-contract", self.trip.allocation_id).json()
        self.assertIsNone(doc["rate"])
        self.assertIsNone(doc["amount"])
        self.assertFalse(doc["sees_money"])
        self.login(self.zl_logist)
        doc = self.get("allocation-contract", self.trip.allocation_id).json()
        self.assertIsNotNone(doc["amount"])

    def test_finance_invoices_reports_closed(self):
        self.login(ZL)
        self.assertEqual(self.get("finance").status_code, 403)
        self.assertEqual(self.get("trip-invoices", self.trip.id).status_code, 403)
        self.assertEqual(self.get("trip-invoice", self.trip.id, "freight").status_code, 403)
        self.assertEqual(self.get("report", "finance").status_code, 403)
        self.assertEqual(self.get("report", "invoices").status_code, 403)
        r = self.get("report", "trips", format="csv")  # вміст як текст — у запасному CSV
        self.assertEqual(r.status_code, 200)
        text = b"".join(r.streaming_content).decode("utf-8")
        self.assertIn(Trip.objects.get(allocation__order__number=1042, seq=9).ttn_number, text)
        self.assertNotIn("Фрахт", text)
        self.assertNotIn("Ставка", text)
        # бухгалтер — бачить
        self.login(self.zl_accountant)
        self.assertEqual(self.get("finance").status_code, 200)
        text = b"".join(self.get("report", "trips", format="csv").streaming_content).decode("utf-8")
        self.assertIn("Фрахт, грн", text)

    def test_customer_dispatcher_does_not_see_budget(self):
        self.login(self.agro_dispatcher)
        data = self.get("order-detail", self.trip.allocation.order_id).json()
        self.assertIsNone(data["budget_rate"])
        self.assertTrue(all(o["rate"] is None for o in data["offers"]))
        self.assertTrue(all(a["rate"] is None for a in data["allocations"]))

    def test_payment_notification_only_to_money_people(self):
        self.login(self.agro_accountant)
        r = self.post("trip-reserve", None, self.trip.id)
        self.assertEqual(r.status_code, 200, r.content)
        got = set(Notification.objects.filter(kind=Notification.Kind.PAYMENT_RESERVED)
                  .values_list("user__email", flat=True))
        self.assertEqual(got, {"director@zernolog.example", "buh@zernolog.example", "logist@zernolog.example"})


class DealActionTests(RolesBase):
    def create_published(self, who):
        nyva = Point.objects.filter(company__code="99000102").first()
        terminal = Point.objects.filter(company__code="99000105").first()
        self.login(who)
        return self.post("order-create", {
            "shipper": nyva.company_id, "consignee": terminal.company_id, "loading_point": nyva.id,
            "unloading_point": terminal.id, "cargo_type": CargoType.objects.get(name="Кукурудза").id,
            "cargo_name": "Кукурудза 3 клас", "cargo_price_per_t": "8500", "total_t": "100", "trip_t": "25", "body": "grain",
            "date_from": "2026-12-28", "date_to": "2027-01-05", "rate_unit": "per_t", "budget_rate": "1800",
            "distance_km": "480", "publish": True,
        })

    def test_orders_only_director_and_logist(self):
        self.assertEqual(self.create_published(self.agro_accountant).status_code, 403)
        self.assertEqual(self.create_published(self.agro_dispatcher).status_code, 403)
        self.assertEqual(self.create_published(AGRO).status_code, 201)

    def test_dispatcher_offers_logist_signs_only_with_flag(self):
        order = Order.objects.get(pk=self.create_published(AGRO).json()["id"])
        # бухгалтер перевізника пропозицію не подає; диспетчер — так, і бачить бюджет і свою ставку
        self.login(self.zl_accountant)
        self.assertEqual(self.post("market-offer", {"rate": "1750", "trips": 4}, order.id).status_code, 403)
        self.login(ZL)
        market = self.get("market").json()
        row = next(o for o in market if o["id"] == order.id)
        self.assertEqual(float(row["budget_rate"]), 1800)
        r = self.post("market-offer", {"rate": "1750", "trips": 4}, order.id)
        self.assertEqual(r.status_code, 201, r.content)
        offer_id = r.json()["offer"]
        row = next(o for o in self.get("market").json() if o["id"] == order.id)
        self.assertEqual(float(row["my_offers"][0]["rate"]), 1750)
        # диспетчер може й відкликати; потім подає знову
        self.assertEqual(self.post("offer-withdraw", None, offer_id).status_code, 200)
        offer_id = self.post("market-offer", {"rate": "1740", "trips": 4}, order.id).json()["offer"]

        # приймає логіст замовника (диспетчер замовника — ні)
        self.login(self.agro_dispatcher)
        self.assertEqual(self.post("offer-accept", {"trips": 4}, offer_id).status_code, 403)
        self.login(AGRO)
        allocation = self.post("offer-accept", {"trips": 4}, offer_id).json()["allocation"]

        # логіст без права підпису — 403; адміністратор ставить галочку — підписує
        r = self.post("allocation-sign", None, allocation)
        self.assertEqual(r.status_code, 403)
        self.assertIn("правом підпису", r.json()["detail"])
        Membership.objects.filter(user__email=AGRO).update(can_sign=True)
        self.assertEqual(self.post("allocation-sign", None, allocation).status_code, 200)
        # у перевізника: диспетчер і логіст без галочки — 403, керівник — завжди
        for who in (ZL, self.zl_logist, self.zl_accountant):
            self.login(who)
            self.assertEqual(self.post("allocation-sign", None, allocation).status_code, 403, who)
        self.login(self.zl_director)
        self.assertEqual(self.post("allocation-sign", None, allocation).status_code, 200)

    def test_reserve_director_and_accountant_only(self):
        self.login(AGRO)  # логіст
        self.assertEqual(self.post("trip-reserve", None, self.trip.id).status_code, 403)
        row = next(r for r in self.get("finance").json()["customer"]["rows"] if r["id"] == self.trip.id)
        self.assertFalse(row["can_reserve"])
        self.login(self.agro_director)
        self.assertEqual(self.post("trip-reserve", None, self.trip.id).status_code, 200)

    def test_trip_actions(self):
        self.login(self.zl_accountant)
        self.assertEqual(self.post("trip-step", {"weight": "25"}, self.trip.id, "load").status_code, 403)
        self.login(ZL)
        self.assertEqual(self.post("trip-cancel", None, self.trip.id).status_code, 403)
        r = self.post("trip-step", {"weight": "25"}, self.trip.id, "load")
        self.assertEqual(r.status_code, 200, r.content)

    def test_fleet_and_documents(self):
        self.login(self.zl_accountant)
        r = self.post("tractors-create", {"make_model": "DAF", "plate": "АЕ1234КК"})
        self.assertEqual(r.status_code, 403)
        self.login(ZL)
        r = self.post("company-documents", {}, self.zl.id)
        self.assertEqual(r.status_code, 403)  # диспетчер документи для акредитації не завантажує


class RequisitesTests(RolesBase):
    def test_only_admin_changes_iban_and_colleagues_are_notified(self):
        iban = self.agro.iban
        self.login(self.agro_director)  # керівник, але не адміністратор
        r = self.post("company-update", {"iban": "UA213223130000026007233566001"}, self.agro.id)
        self.assertEqual(r.status_code, 403)
        self.agro.refresh_from_db()
        self.assertEqual(self.agro.iban, iban)
        self.assertFalse(Notification.objects.filter(kind=Notification.Kind.REQUISITES_CHANGED).exists())

        self.login(AGRO)  # адміністратор
        r = self.post("company-update", {"iban": "UA213223130000026007233566001", "bank_name": "Інший банк"},
                      self.agro.id)
        self.assertEqual(r.status_code, 200, r.content)
        got = Notification.objects.filter(kind=Notification.Kind.REQUISITES_CHANGED)
        self.assertEqual(set(got.values_list("user__email", flat=True)),
                         {"director@agro-shid.example", "buh@agro-shid.example", "dispatch2@agro-shid.example"})
        self.assertIn("IBAN", got.first().text)
        self.assertNotIn("UA2132", got.first().text)  # нове значення в сповіщенні не показуємо

    def test_no_change_no_notification(self):
        self.login(AGRO)
        self.post("company-update", {"iban": self.agro.iban}, self.agro.id)
        self.assertFalse(Notification.objects.filter(kind=Notification.Kind.REQUISITES_CHANGED).exists())


class TeamSignFlagTests(RolesBase):
    def test_only_admin_sets_sign_flag(self):
        logist = Membership.objects.get(user__email="logist@zernolog.example")
        self.login(self.zl_director)  # не адміністратор
        self.assertEqual(self.post("team-member-update", {"can_sign": True}, logist.id).status_code, 403)
        self.login(ZL)
        self.assertEqual(self.post("team-member-update", {"can_sign": True}, logist.id).status_code, 200)
        logist.refresh_from_db()
        self.assertTrue(logist.can_sign)
        row = next(m for m in self.get("team").json()["members"] if m["id"] == logist.id)
        self.assertTrue(row["can_sign"])
        self.assertEqual(self.post("team-member-update", {"can_sign": "може"}, logist.id).status_code, 400)


class DemoColleaguesTests(TestCase):
    def test_command_adds_colleagues(self):
        call_command("load_demo_trips", stdout=io.StringIO())
        call_command("load_demo_colleagues", stdout=io.StringIO())
        call_command("load_demo_colleagues", stdout=io.StringIO())  # повторний запуск нічого не дублює
        zl = Membership.objects.get(user__email=ZL)
        self.assertEqual(roles.working(zl.company).count(), 4)
        self.assertFalse(roles.allowed(zl, roles.MONEY))
        self.assertTrue(Membership.objects.get(user__email=AGRO).can_sign)
