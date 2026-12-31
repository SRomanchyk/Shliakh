"""Сповіщення (С-4): хто отримує, хто ні; прочитання; збій пошти не ламає дію."""

import io
from smtplib import SMTPException
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from companies import services as company_services
from companies.models import Company, CompanyDocument, Membership
from fleet.models import Tractor
from orders.models import CargoType, Order
from points.models import Point
from trips import services as trip_services
from trips.models import Dispute, Trip

from .models import Notification, NotificationSettings
from .services import notify

AGRO = "logist@agro-shid.example"        # замовник 1042
ZL = "dispatch@zernolog.example"         # перевізник, зерновози
DK = "dispatch@dnipro-cargo.example"     # перевізник
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/06–08
NYVA = "agronom@nyva.example"            # відправник 1042
TERMINAL = "terminal@chzt.example"       # одержувач 1042
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний

K = Notification.Kind
User = get_user_model()


class NotificationTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.operator = User.objects.create_superuser(email="operator@shliakh.example", password="x")
        # колега диспетчера Зерно-Логістик: отримує сповіщення про дії свого колеги
        cls.zl_company = Membership.objects.get(user__email=ZL).company
        cls.zl_colleague = User.objects.create_user(email="director@zernolog.example", password="x")
        Membership.objects.create(user=cls.zl_colleague, company=cls.zl_company, position="director")

    def user(self, email):
        return User.objects.get(email=email)

    def login(self, email):
        self.client.force_login(self.user(email))

    def post(self, name, data=None, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    def kinds(self, email):
        return list(Notification.objects.filter(user__email=email).values_list("kind", flat=True))


class DealEventsTests(NotificationTestBase):
    def create_published(self):
        nyva = Point.objects.filter(company__code="99000102").first()
        terminal = Point.objects.filter(company__code="99000105").first()
        self.login(AGRO)
        r = self.post("order-create", {
            "shipper": nyva.company_id, "consignee": terminal.company_id, "loading_point": nyva.id,
            "unloading_point": terminal.id, "cargo_type": CargoType.objects.get(name="Кукурудза").id,
            "cargo_name": "Кукурудза 3 клас", "cargo_price_per_t": "8500", "total_t": "100", "trip_t": "25",
            "body": "grain", "date_from": "2026-12-28", "date_to": "2027-01-05", "rate_unit": "per_t",
            "budget_rate": "1800", "distance_km": "480", "publish": True,
        })
        self.assertEqual(r.status_code, 201, r.content)
        return Order.objects.get(pk=r.json()["id"])

    def test_full_deal_notifies_right_parties(self):
        order = self.create_published()
        Notification.objects.all().delete()

        # нова пропозиція → замовнику (і лист), перевізнику-автору — ні
        self.login(ZL)
        with self.captureOnCommitCallbacks(execute=True):
            zl_offer = self.post("market-offer", {"rate": "1750", "trips": 4}, order.id).json()["offer"]
        self.assertEqual(self.kinds(AGRO), [K.OFFER_NEW])
        self.assertEqual(self.kinds(ZL), [])
        self.assertEqual([m.to for m in mail.outbox], [[AGRO]])
        self.assertIn(f"/cabinet/orders/{order.id}", mail.outbox[0].body)
        self.login(DK)
        self.post("market-offer", {"rate": "1790", "trips": 2}, order.id)

        # прийнято → ZL (обидва працівники, крім автора дії — тут автор із замовника); DK — відхилено
        Notification.objects.all().delete()
        self.login(AGRO)
        allocation = self.post("offer-accept", {"trips": 4}, zl_offer).json()["allocation"]
        self.assertEqual(self.kinds(ZL), [K.OFFER_ACCEPTED])
        self.assertEqual(self.kinds(self.zl_colleague.email), [K.OFFER_ACCEPTED])
        self.assertEqual(self.kinds(DK), [K.OFFER_REJECTED])
        self.assertEqual(self.kinds(AGRO), [])
        self.assertEqual(self.kinds(MLYN), [])

        # підпис замовника → перевізнику; підпис перевізника → обом (крім того, хто підписав)
        Notification.objects.all().delete()
        self.post("allocation-sign", None, allocation)
        self.assertEqual(self.kinds(ZL), [K.CONTRACT_SIGNED])
        self.assertEqual(self.kinds(AGRO), [])
        Notification.objects.all().delete()
        # у перевізника двоє: диспетчер договір не підписує (права за посадами), підписує керівник
        self.login(ZL)
        self.assertEqual(self.post("allocation-sign", None, allocation).status_code, 403)
        self.client.force_login(self.zl_colleague)
        self.post("allocation-sign", None, allocation)
        self.assertEqual(self.kinds(AGRO), [K.CONTRACT_SIGNED])
        self.assertEqual(self.kinds(ZL), [K.CONTRACT_SIGNED])
        self.assertEqual(self.kinds(self.zl_colleague.email), [])
        self.login(ZL)
        self.assertIn("обома сторонами", Notification.objects.get(user__email=AGRO).text)

        # рейс призначено → замовнику й відправнику; одержувачу — ні (машину ще не завантажено); чужим — ні
        Notification.objects.all().delete()
        tractor = Tractor.objects.filter(carrier=self.zl_company).first()
        r = self.post("trip-create", {"allocation": allocation, "tractor": tractor.id, "date": "2026-12-29"})
        self.assertEqual(r.status_code, 201, r.content)
        for email in (AGRO, NYVA):
            self.assertEqual(self.kinds(email), [K.TRIP_ASSIGNED], email)
        for email in (ZL, DK, MLYN, TERMINAL):
            self.assertEqual(self.kinds(email), [], email)
        n = Notification.objects.get(user__email=AGRO)
        self.assertEqual(n.link, f"/cabinet/trips/{r.json()['id']}")


class TripEventsTests(NotificationTestBase):
    def test_cabinet_step_notifies_customer_and_consignee(self):
        trip = Trip.objects.get(allocation__order__number=1042, seq=10)  # заплановано, перевізник ПТ
        self.login(NYVA)
        r = self.post("trip-step", None, trip.id, "arrive_loading")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.kinds(AGRO), [K.TRIP_PROGRESS])
        self.assertEqual(self.kinds(TERMINAL), [])   # прибуття на завантаження одержувачу — шум (хвиля Д-1)
        self.assertEqual(self.kinds(NYVA), [])   # сам зробив (його колеги в перевізника — отримають)
        self.assertEqual(self.kinds(MLYN), [])
        self.assertIn("прибула на завантаження", Notification.objects.get(user__email=AGRO).text)
        # завантажено → одержувачу (машина їде до нього), відправнику — ні
        Notification.objects.all().delete()
        r = self.post("trip-step", {"weight": "25", "ticket": "Т-1"}, trip.id, "load")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.kinds(TERMINAL), [K.TRIP_PROGRESS])
        self.assertFalse(Notification.objects.filter(company=trip.order.shipper).exclude(
            company__in=[trip.order.customer, trip.order.consignee, trip.allocation.carrier]).exists())

    def test_driver_accident_is_urgent_for_carrier_and_customer(self):
        trip = Trip.objects.filter(allocation__carrier=self.zl_company, status=Trip.Status.PLANNED).first()
        self.login(ZL)
        path = self.client.post(reverse("api:driver-invite", args=[trip.driver_id])).json()["path"]
        self.client.logout()
        token = path.removeprefix("/d/")
        r = self.client.post(reverse("api:driver-step", args=[token, trip.id, "incident"]),
                             {"kind": "accident", "note": "Зіткнення на трасі М-04"})
        self.assertEqual(r.status_code, 200, r.content)
        customer = trip.order.customer
        for n in Notification.objects.filter(kind=K.INCIDENT):
            self.assertTrue(n.urgent)
        self.assertEqual(set(Notification.objects.filter(kind=K.INCIDENT).values_list("company_id", flat=True)),
                         {self.zl_company.id, customer.id})
        self.assertEqual(self.kinds(ZL), [K.INCIDENT])  # водій — не користувач, диспетчер отримує
        self.assertEqual(Notification.objects.filter(company=trip.order.shipper, kind=K.INCIDENT).count(),
                         0 if trip.order.shipper_id not in (customer.id, self.zl_company.id) else 1)

    def test_driver_delay_notifies_customer_and_consignee(self):
        trip = Trip.objects.filter(allocation__carrier=self.zl_company, status=Trip.Status.PLANNED).first()
        self.login(ZL)
        token = self.client.post(reverse("api:driver-invite", args=[trip.driver_id])).json()["path"][3:]
        self.client.logout()
        r = self.client.post(reverse("api:driver-step", args=[token, trip.id, "delay"]),
                             {"minutes": 40, "reason": "Черга на в'їзді"})
        self.assertEqual(r.status_code, 200, r.content)
        o = trip.order
        got = set(Notification.objects.filter(kind=K.TRIP_PROGRESS).values_list("company_id", flat=True))
        # машина ще не завантажена: затримку отримує склад, до якого вона їде зараз — відправник
        self.assertEqual(got, {o.customer_id, o.shipper_id, self.zl_company.id})
        self.assertIn("+40 хв", Notification.objects.filter(company=o.customer).first().text)
        self.assertEqual(self.kinds(ZL), [K.TRIP_PROGRESS])  # водій — не перевізник: диспетчер отримує

    def test_driver_repeat_does_not_duplicate(self):
        trip = Trip.objects.filter(allocation__carrier=self.zl_company, status=Trip.Status.PLANNED).first()
        self.login(ZL)
        token = self.client.post(reverse("api:driver-invite", args=[trip.driver_id])).json()["path"][3:]
        self.client.logout()
        url = reverse("api:driver-step", args=[token, trip.id, "arrive_loading"])
        self.client.post(url, {"client_id": "abcdefgh123"})
        self.client.post(url, {"client_id": "abcdefgh123"})
        self.assertEqual(Notification.objects.filter(company=trip.order.customer, kind=K.TRIP_PROGRESS).count(), 1)
        # крок водія бачать і диспетчер, і директор перевізника — по одному сповіщенню
        self.assertEqual(self.kinds(ZL), [K.TRIP_PROGRESS])
        self.assertEqual(Notification.objects.filter(user=self.zl_colleague, kind=K.TRIP_PROGRESS).count(), 1)

    def test_dispute_open_and_decision_notify_all_participants(self):
        trip = Trip.objects.get(allocation__order__number=1042, seq=7)  # у дорозі, перевізник ПТ
        self.login(NYVA)
        r = self.client.post(reverse("api:trip-dispute", args=[trip.id]),
                             {"reason": "shortage", "description": "Недостача 0,4 т"}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        for email in (AGRO, PT, TERMINAL):
            self.assertEqual(self.kinds(email), [K.DISPUTE_OPENED], email)
        self.assertEqual(self.kinds(NYVA), [])
        self.assertEqual(self.kinds(MLYN), [])
        self.assertEqual(self.kinds(ZL), [])  # перевізник замовлення, але не цього рейсу

        Notification.objects.all().delete()
        trip_services.resolve_dispute(Dispute.objects.get(), "Недостача в межах норми.", self.operator)
        for email in (AGRO, PT, TERMINAL, NYVA):
            self.assertEqual(self.kinds(email), [K.DISPUTE_DECIDED], email)
        self.assertEqual(self.kinds(MLYN), [])
        self.assertIn("вирішено", Notification.objects.get(user__email=AGRO).text)

    def test_reserve_notifies_carrier_without_commission(self):
        trip = Trip.objects.get(allocation__order__number=1042, seq=9)
        self.login(AGRO)
        r = self.client.post(reverse("api:trip-reserve", args=[trip.id]))
        self.assertEqual(r.status_code, 200, r.content)
        carrier_email = Membership.objects.filter(company=trip.allocation.carrier).first().user.email
        self.assertEqual(self.kinds(carrier_email), [K.PAYMENT_RESERVED])
        self.assertNotIn("коміс", Notification.objects.get(user__email=carrier_email).text)
        self.assertEqual(self.kinds(AGRO), [])
        self.assertEqual(self.kinds(MLYN), [])


class CompanyEventsTests(NotificationTestBase):
    def test_accreditation_and_rejected_document(self):
        mlyn = Membership.objects.get(user__email=MLYN).company
        Company.objects.filter(pk=mlyn.pk).update(accreditation=0)
        mlyn.refresh_from_db()
        company_services.set_accreditation(mlyn, 1, self.operator)
        self.assertEqual(self.kinds(MLYN), [K.ACCREDITATION])
        self.assertIn("акредитовано", Notification.objects.get(user__email=MLYN).text)
        self.assertEqual(self.kinds(AGRO), [])

        doc = CompanyDocument.objects.create(company=mlyn, kind="edr", file="companies/docs/x.pdf")
        company_services.review_document(doc, CompanyDocument.Status.APPROVED, self.operator)
        self.assertEqual(self.kinds(MLYN), [K.ACCREDITATION])  # «перевірено» — без сповіщення
        company_services.review_document(doc, CompanyDocument.Status.REJECTED, self.operator, "Нечитабельний скан")
        self.assertEqual(sorted(self.kinds(MLYN)), sorted([K.ACCREDITATION, K.DOCUMENT_REJECTED]))
        self.assertIn("Нечитабельний скан", Notification.objects.get(kind=K.DOCUMENT_REJECTED).text)

    def test_disabled_member_gets_nothing(self):
        Membership.objects.filter(user=self.zl_colleague).update(is_active=False)
        notify(self.zl_company, K.ACCREDITATION, "Тест")
        self.assertEqual(self.kinds(self.zl_colleague.email), [])
        self.assertEqual(self.kinds(ZL), [K.ACCREDITATION])


class MailTests(NotificationTestBase):
    def test_mail_failure_does_not_break_action(self):
        trip = Trip.objects.get(allocation__order__number=1042, seq=10)
        self.login(NYVA)
        with mock.patch("notifications.services.send_mail", side_effect=SMTPException("down")), \
                self.assertLogs("notifications.services", level="ERROR"), \
                self.captureOnCommitCallbacks(execute=True):
            r = self.post("trip-step", None, trip.id, "arrive_loading")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Trip.objects.get(pk=trip.pk).status, Trip.Status.LOADING)
        self.assertEqual(self.kinds(AGRO), [K.TRIP_PROGRESS])

    def test_email_preference_off(self):
        NotificationSettings.objects.create(user=self.user(AGRO), email=False)
        with self.captureOnCommitCallbacks(execute=True):
            notify(Membership.objects.get(user__email=AGRO).company, K.ACCREDITATION, "Тест")
        self.assertEqual(self.kinds(AGRO), [K.ACCREDITATION])  # у кабінеті є
        self.assertEqual(mail.outbox, [])                     # листа немає

    def test_no_mail_if_action_rolled_back(self):
        company = Membership.objects.get(user__email=AGRO).company
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            try:
                from django.db import transaction
                with transaction.atomic():
                    notify(company, K.ACCREDITATION, "Тест")
                    raise RuntimeError
            except RuntimeError:
                pass
        self.assertEqual(callbacks, [])
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self.kinds(AGRO), [])


class NotificationApiTests(NotificationTestBase):
    def setUp(self):
        self.agro = Membership.objects.get(user__email=AGRO).company
        self.old = notify(self.agro, K.ACCREDITATION, "Старе")[0]
        self.new = notify(self.agro, K.OFFER_NEW, "Нове", "/cabinet/orders/1")[0]
        notify(self.zl_company, K.OFFER_ACCEPTED, "Чуже")

    def get(self, name, *args):
        return self.client.get(reverse(f"api:{name}", args=args)).json()

    def test_list_only_mine_unread_first(self):
        self.login(AGRO)
        self.post("notification-read", None, self.new.id)
        data = self.get("notifications")
        self.assertEqual(data["unread"], 1)
        self.assertEqual([i["text"] for i in data["items"]], ["Старе", "Нове"])  # непрочитане — першим
        self.assertEqual(self.get("notifications-unread"), {"unread": 1})

    def test_cannot_read_foreign(self):
        self.login(ZL)
        self.assertEqual(self.post("notification-read", None, self.new.id).status_code, 404)
        self.assertIsNone(Notification.objects.get(pk=self.new.pk).read_at)

    def test_read_all(self):
        self.login(AGRO)
        self.assertEqual(self.post("notifications-read-all").json()["unread"], 0)
        self.assertEqual(Notification.objects.filter(user__email=ZL, read_at__isnull=True).count(), 1)

    def test_email_setting(self):
        self.login(AGRO)
        self.assertTrue(self.get("notifications-settings")["email"])
        self.assertEqual(self.post("notifications-settings", {"email": "ні"}).status_code, 400)
        self.assertFalse(self.post("notifications-settings", {"email": False}).json()["email"])
        self.assertFalse(NotificationSettings.wants_email(self.user(AGRO)))

    def test_blocked_company_still_reads(self):
        company_services.block_company(self.agro, "Перевірка", self.operator)
        self.login(AGRO)
        self.assertEqual(self.post("notification-read", None, self.old.id).status_code, 200)
        self.assertEqual(self.post("notifications-read-all").status_code, 200)

    def test_anonymous_denied(self):
        self.assertIn(self.client.get(reverse("api:notifications")).status_code, (401, 403))
