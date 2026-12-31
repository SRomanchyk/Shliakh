"""Переадресація й переїзд рейсу (docs/exception-processes.md, розділ 2; хвиля 2, задача 2.6):
запит замовника, доплата з правами посад, зустрічна пропозиція, строки, доступ старого й нового
одержувача, відмітка до ТТН, додаткова угода, сторінка водія, реєстр у Excel."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from companies.models import Company, Membership
from fleet.models import DriverAccess
from notifications.models import Notification
from points.models import Point
from tracking.models import ShareLink
from trips import change_services as changes
from trips.models import Trip, TripChangeRequest, TripEvent

User = get_user_model()
P = Membership.Position
R = TripChangeRequest
S = Trip.Status

AGRO = "logist@agro-shid.example"        # замовник 1042 (логіст)
ZL = "dispatch@zernolog.example"         # перевізник 1042/09–12 (диспетчер)
PT = "dispatch@pivdentrans.example"      # перевізник 1042/06–08 (диспетчер, єдиний працівник)
NYVA = "agronom@nyva.example"            # відправник 1042
TERMINAL = "terminal@chzt.example"       # одержувач 1042
DUNAI = "port@dunai-agro.example"        # інший одержувач (Ізмаїл)


class RedirectBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.planned = Trip.objects.get(allocation__order__number=1042, seq=10)      # ZL, завтра
        cls.in_transit = Trip.objects.get(allocation__order__number=1042, seq=7)   # PT, у дорозі, ТТН зафіксована
        cls.agro = Membership.objects.get(user__email=AGRO).company
        cls.zl = Membership.objects.get(user__email=ZL).company
        cls.terminal = Membership.objects.get(user__email=TERMINAL).company
        cls.dunai = Membership.objects.get(user__email=DUNAI).company
        cls.izmail = Point.objects.get(name="Дунай-Агротермінал, Ізмаїл")
        cls.vorskla = Point.objects.get(name="Ворскла-Елеватор, Полтава")
        old = cls.in_transit.order.unloading_point
        # друга точка того самого одержувача (термінал Б того самого порту)
        cls.terminal_b = Point.objects.create(
            name="Зерновий термінал Б, порт Чорноморськ", kind=old.kind, use=Point.Use.UNLOADING,
            settlement=old.settlement, street="вул. Транспортна", building="15", lat=Decimal("46.301000"),
            lng=Decimal("30.655000"), company=cls.terminal, added_by=cls.terminal,
        )

    @staticmethod
    def colleague(email, company, position, **extra):
        user = User.objects.create_user(email=email, password="x", first_name="Колега", last_name=position)
        Membership.objects.create(user=user, company=company, position=position, **extra)
        return user

    def login(self, who):
        self.client.force_login(who if isinstance(who, User) else User.objects.get(email=who))

    def state(self, trip):
        return self.client.get(reverse("api:trip-changes", args=[trip.id]))

    def redirect(self, trip, point=None, consignee=None, rate=None, unit="per_trip", kind="redirect", **extra):
        data = {"kind": kind, "point": (point or self.izmail).id, "reason": "Партію перепродано млину",
                "surcharge_rate": rate, "surcharge_unit": unit, **extra}
        if kind == "redirect":
            data["consignee"] = (consignee or self.dunai).id
        return self.client.post(reverse("api:trip-changes", args=[trip.id]), data, content_type="application/json")

    def act(self, req, action, **data):
        return self.client.post(reverse("api:trip-change-action", args=[req.id, action]), data,
                                content_type="application/json")


class RedirectInTransitTests(RedirectBase):
    def test_redirect_with_surcharge_full_cycle(self):
        trip = self.in_transit
        ShareLink.objects.create(trip=trip)
        self.login(TERMINAL)
        self.assertEqual(self.client.get(reverse("api:trip-detail", args=[trip.id])).status_code, 200)
        self.login(AGRO)
        before = timezone.now()
        r = self.redirect(trip, rate="1500")
        self.assertEqual(r.status_code, 201, r.content)
        req = R.objects.get(trip=trip, kind=R.Kind.REDIRECT)
        self.assertEqual((req.state, req.approver_side, req.stage), (R.State.PENDING, "carrier", "unloading"))
        self.assertEqual(req.surcharge_amount, Decimal("1500.00"))
        # машина в дорозі — 30 хв на відповідь (розділ 2.5)
        self.assertLess(abs((req.deadline - before - datetime.timedelta(minutes=30)).total_seconds()), 60)
        self.assertEqual({c["field"] for c in req.changes}, {"unloading_point", "consignee"})
        note = Notification.objects.filter(user__email=PT, kind=Notification.Kind.CHANGE_REQUESTED).latest("id")
        self.assertIn("1500 грн", note.text)
        # нічого ще не змінено
        trip.refresh_from_db()
        self.assertIsNone(trip.consignee_override)

        self.login(PT)  # компанія з однієї людини може все
        item = self.state(trip).json()["items"][0]
        self.assertTrue(item["can_approve"])
        self.assertEqual(Decimal(item["surcharge_rate"]), Decimal("1500"))
        r = self.act(req, "approve")
        self.assertEqual(r.status_code, 200, r.content)
        trip.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(trip.cur_consignee, self.dunai)
        self.assertEqual(trip.cur_unloading_point, self.izmail)
        self.assertTrue(req.after_loading)  # відмітка до ТТН
        self.assertTrue(req.addendum_number)
        self.assertEqual(trip.ttn_data["consignee"]["name"], str(self.terminal))  # ТТН не переписується
        self.assertTrue(TripEvent.objects.filter(trip=trip, note__startswith="Переадресація").exists())
        self.assertFalse(ShareLink.objects.filter(trip=trip).exists())
        # маршрут на карті — нова точка
        detail = self.client.get(reverse("api:trip-detail", args=[trip.id])).json()
        self.assertEqual(detail["route"]["to"]["name"], self.izmail.name)

        # старий одержувач більше не бачить рейс; новий бачить як одержувач
        self.login(TERMINAL)
        self.assertEqual(self.client.get(reverse("api:trip-detail", args=[trip.id])).status_code, 404)
        self.assertTrue(Notification.objects.filter(user__email=TERMINAL, text__contains="до вас не приїде").exists())
        self.login(DUNAI)
        d = self.client.get(reverse("api:trip-detail", args=[trip.id]))
        self.assertEqual(d.status_code, 200)
        self.assertIn("consignee", d.json()["my_roles"])
        self.assertTrue(Notification.objects.filter(user__email=DUNAI, text__startswith="До вас їде машина").exists())
        rows = self.client.get(reverse("api:trip-list"), {"limit": 50}).json()
        rows = rows["results"] if isinstance(rows, dict) else rows
        self.assertIn(trip.id, [t["id"] for t in rows])

        # водій бачить нову адресу, диспетчер — що водій відкрив новий маршрут
        token = DriverAccess.issue(trip.driver)
        mine = [t for t in self.client.get(f"/api/driver/{token}/").json()["trips"] if t["id"] == trip.id][0]
        self.assertEqual(mine["to"]["name"], self.izmail.name)
        self.assertEqual(mine["consignee"], str(self.dunai))
        self.assertEqual(len(mine["route_changes"]), 1)
        req.refresh_from_db()
        self.assertIsNotNone(req.driver_seen_at)

    def test_addendum_document_and_signatures(self):
        trip = self.in_transit
        self.login(AGRO)
        self.redirect(trip, rate="40", unit="per_t")
        req = R.objects.get(trip=trip)
        self.assertEqual(req.surcharge_amount, (Decimal("40") * trip.loaded_t).quantize(Decimal("0.01")))
        self.login(PT)
        self.act(req, "approve")
        req.refresh_from_db()
        url = reverse("api:trip-change-addendum", args=[req.id])
        doc = self.client.get(url).json()
        self.assertEqual(doc["number"], req.addendum_number)
        self.assertEqual(Decimal(doc["surcharge_rate"]), Decimal("40"))
        # хвиля 4: доплата за тонну — остаточно за вагою на вивантаженні
        self.assertIn("остаточно — за вагою на вивантаженні", doc["surcharge_terms"])
        self.assertTrue(doc["can_sign"])
        self.assertEqual(self.act(req, "sign-addendum").status_code, 200)
        self.assertEqual(self.act(req, "sign-addendum").status_code, 403)  # двічі не можна
        self.login(AGRO)
        self.assertEqual(self.act(req, "sign-addendum").status_code, 200)
        req.refresh_from_db()
        self.assertTrue(req.addendum_signed)
        # одержувач додаткової угоди не бачить
        self.login(DUNAI)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_carrier_cannot_request_and_expiry_keeps_route(self):
        trip = self.in_transit
        self.login(PT)
        self.assertEqual(self.redirect(trip).status_code, 403)
        self.login(AGRO)
        self.assertEqual(self.redirect(trip).status_code, 201)
        self.assertEqual(self.redirect(trip, point=self.terminal_b, kind="relocate").status_code, 400)  # один запит
        req = R.objects.get(trip=trip)
        changes.expire_overdue(now=req.deadline + datetime.timedelta(minutes=1))
        req.refresh_from_db()
        trip.refresh_from_db()
        self.assertEqual(req.state, R.State.EXPIRED)
        self.assertIsNone(trip.consignee_override)
        self.assertEqual(trip.cur_unloading_point, trip.order.unloading_point)

    def test_relocate_same_consignee_and_validation(self):
        trip = self.in_transit
        self.login(AGRO)
        # переадресація на того самого одержувача — це переїзд
        r = self.redirect(trip, point=self.terminal_b, consignee=self.terminal)
        self.assertEqual(r.status_code, 400)
        r = self.redirect(trip, point=trip.order.unloading_point, kind="relocate")
        self.assertEqual(r.status_code, 400)  # та сама точка
        r = self.redirect(trip, point=self.terminal_b, kind="relocate", stage="unloading", rate="")
        self.assertEqual(r.status_code, 201, r.content)
        req = R.objects.get(trip=trip)
        self.assertFalse(req.has_surcharge)
        self.assertIsNone(req.addendum_number or None)
        self.login(PT)
        self.act(req, "approve")
        trip.refresh_from_db()
        self.assertEqual(trip.cur_unloading_point, self.terminal_b)
        self.assertEqual(trip.cur_consignee, self.terminal)  # одержувач той самий — доступ лишається
        self.login(TERMINAL)
        self.assertEqual(self.client.get(reverse("api:trip-detail", args=[trip.id])).status_code, 200)
        req.refresh_from_db()
        self.assertEqual(req.addendum_number, "")  # без доплати додаткова угода не потрібна

    def test_redirect_from_unloading_queue_counts_idle(self):
        trip = self.in_transit
        now = timezone.now()
        Trip.objects.filter(pk=trip.pk).update(status=S.UNLOADING, arrived_unloading_at=now - datetime.timedelta(hours=5))
        self.login(AGRO)
        self.redirect(trip, rate="2000")
        req = R.objects.get(trip=trip)
        self.login(PT)
        self.assertEqual(self.act(req, "approve").status_code, 200)
        trip.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(trip.status, S.IN_TRANSIT)
        self.assertIsNone(trip.arrived_unloading_at)
        self.assertEqual(req.idle_hours, Decimal("2.00"))  # 5 год − 3 год норми
        self.assertEqual(req.idle_amount, Decimal("700.00"))  # 350 грн/год

    def test_changes_excel_report(self):
        self.login(AGRO)
        self.redirect(self.in_transit, rate="1500")
        r = self.client.get("/api/reports/changes/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])
        csv = b"".join(self.client.get("/api/reports/changes/", {"format": "csv"}).streaming_content).decode("utf-8")
        self.assertIn("Переадресація", csv)
        self.assertIn("1500", csv)
        self.assertEqual(self.client.get("/api/reports/changes/", {"kind": "nope"}).status_code, 400)


class RedirectRolesTests(RedirectBase):
    def test_dispatcher_sees_no_sums_and_cannot_approve_surcharge(self):
        trip = self.planned
        logist = self.colleague("logist@zernolog.example", self.zl, P.LOGIST)
        self.login(AGRO)
        before = timezone.now()
        self.assertEqual(self.redirect(trip, rate="1000").status_code, 201)
        req = R.objects.get(trip=trip)
        # до виїзду із завантаження — 2 год на відповідь
        self.assertLess(abs((req.deadline - before - datetime.timedelta(hours=2)).total_seconds()), 60)
        self.login(ZL)
        item = self.state(trip).json()["items"][0]
        self.assertTrue(item["has_surcharge"])
        self.assertIsNone(item["surcharge_rate"])
        self.assertIsNone(item["surcharge_amount"])
        self.assertFalse(item["can_approve"])
        self.assertFalse(item["can_counter"])
        self.assertEqual(self.act(req, "approve").status_code, 403)
        note = Notification.objects.filter(user__email=ZL, kind=Notification.Kind.CHANGE_REQUESTED).latest("id")
        self.assertNotIn("1000", note.text)
        self.login(logist)
        self.assertTrue(self.state(trip).json()["items"][0]["can_approve"])

    def test_dispatcher_approves_without_surcharge(self):
        trip = self.planned
        self.colleague("logist@zernolog.example", self.zl, P.LOGIST)
        self.login(AGRO)
        self.redirect(trip)
        req = R.objects.get(trip=trip)
        self.login(ZL)
        self.assertEqual(self.act(req, "approve").status_code, 200)
        trip.refresh_from_db()
        self.assertEqual(trip.cur_consignee, self.dunai)
        req.refresh_from_db()
        self.assertFalse(req.after_loading)
        # ТТН ще не зафіксована — будується з нових даних
        self.assertEqual(trip.ttn["consignee"]["name"], str(self.dunai))
        # до завантаження новий одержувач рейсу ще не бачить (як і будь-який одержувач)
        self.login(DUNAI)
        self.assertEqual(self.client.get(reverse("api:trip-detail", args=[trip.id])).status_code, 404)

    def test_counter_offer_once_then_customer_decides(self):
        trip = self.planned
        logist = self.colleague("logist@zernolog.example", self.zl, P.LOGIST)
        self.login(AGRO)
        self.redirect(trip, rate="1000")
        req = R.objects.get(trip=trip)
        self.login(ZL)
        self.assertEqual(self.act(req, "counter", surcharge_rate="1800").status_code, 403)
        self.login(logist)
        r = self.act(req, "counter", surcharge_rate="1800", note="+180 км і платна дорога")
        self.assertEqual(r.status_code, 200, r.content)
        req.refresh_from_db()
        self.assertEqual((req.approver_side, req.surcharge_rate, req.proposed_rate),
                         ("customer", Decimal("1800.00"), Decimal("1000.00")))
        self.assertEqual(self.act(req, "approve").status_code, 403)  # тепер відповідає замовник
        self.login(AGRO)
        self.assertEqual(self.act(req, "counter", surcharge_rate="1500").status_code, 403)
        self.assertEqual(self.act(req, "approve").status_code, 200)
        req.refresh_from_db()
        self.assertEqual((req.state, req.surcharge_amount), (R.State.APPROVED, Decimal("1800.00")))
        self.assertTrue(req.addendum_number)

    def test_relocate_loading_point_before_departure(self):
        trip = self.planned
        self.login(AGRO)
        r = self.redirect(trip, point=self.vorskla, kind="relocate", stage="loading", point_note="Ворота №2")
        self.assertEqual(r.status_code, 201, r.content)
        req = R.objects.get(trip=trip)
        self.login(ZL)  # без доплати — диспетчер може
        self.assertEqual(self.act(req, "approve").status_code, 200)
        trip.refresh_from_db()
        self.assertEqual(trip.cur_loading_point, self.vorskla)
        self.assertEqual(trip.cur_loading_note, "Ворота №2")
        self.assertEqual(trip.ttn["loading_point"], self.vorskla.address)
        # у дорозі переїзд на завантаженні вже неможливий
        self.login(AGRO)
        r = self.redirect(self.in_transit, point=self.vorskla, kind="relocate", stage="loading")
        self.assertEqual(r.status_code, 400)

    def test_consignee_and_shipper_cannot_request(self):
        self.login(NYVA)
        self.assertEqual(self.redirect(self.planned).status_code, 403)
        self.assertFalse(self.state(self.planned).json()["can_request_route"])
        self.login(AGRO)
        data = self.state(self.planned).json()
        self.assertTrue(data["can_request_route"])
        self.assertTrue(data["route"]["loading_allowed"])
        self.assertEqual(data["route"]["answer_minutes"], 120)
        self.assertFalse(Company.objects.get(pk=self.dunai.pk).blocked_at)
