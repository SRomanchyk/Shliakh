"""Готовність до демо: дати від дня показу, «Призначити рейс» після підпису, reset_demo."""

import datetime
import io
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from billing.models import TripPayment
from companies.models import Company, CompanyDocument, Membership
from fleet.models import Tractor
from orders import services as orders
from orders.models import CargoType, Order
from points.models import Point
from tracking.models import Position
from trips.demo_clock import BASE_DAY, KYIV
from trips.models import Trip

D = datetime.date
S = Trip.Status
SHOW = D(2027, 1, 15)
PT = "dispatch@pivdentrans.example"


def quiet(name, **kw):
    call_command(name, stdout=io.StringIO(), **kw)


class DemoDatesTests(TestCase):
    def test_default_day_in_tests_is_base_day(self):
        quiet("load_demo_orders")
        o = Order.objects.get(number=1042)
        self.assertEqual((o.date_from, o.date_to), (D(2026, 12, 16), D(2026, 12, 23)))
        self.assertEqual(BASE_DAY, D(2026, 12, 20))

    def test_everything_shifts_to_show_day(self):
        quiet("load_demo_tracking", day=SHOW.isoformat())
        now = datetime.datetime.combine(SHOW, datetime.time(13, 20), tzinfo=KYIV)
        dates = dict(Order.objects.values_list("number", "date_from"))
        self.assertEqual(dates, {1036: D(2027, 1, 4), 1042: D(2027, 1, 11), 1047: D(2027, 1, 17), 1048: D(2027, 1, 22)})
        self.assertEqual(Order.objects.get(number=1042).status, Order.Status.IN_PROGRESS)
        self.assertEqual(Order.objects.get(number=1036).status, Order.Status.COMPLETED)

        trips = Trip.objects.filter(allocation__order__number=1042)
        for t in trips.filter(status=S.DELIVERED):
            self.assertLess(t.delivered_at, now)
            self.assertLess(t.date, SHOW)
        for t in trips.filter(status=S.IN_TRANSIT):
            self.assertLess(t.departed_loading_at, now)
            self.assertGreater(t.eta_unloading_at, now)  # прибуде за кілька годин
            self.assertLess(t.eta_unloading_at, now + datetime.timedelta(hours=8))
            last = Position.objects.filter(trip=t).order_by("-at").first()
            self.assertLessEqual(last.at, now)
        self.assertLess(trips.get(status=S.UNLOADING).arrived_unloading_at, now)
        self.assertEqual(trips.get(status=S.LOADING).date, SHOW)
        self.assertTrue(all(t.date > SHOW for t in trips.filter(status=S.PLANNED)))

    def test_documents_shift_and_keep_meaning(self):
        quiet("load_demo_companies")
        quiet("load_demo_documents", day=SHOW.isoformat())
        doc = CompanyDocument.objects.get(company__code="9900011012", status=CompanyDocument.Status.REJECTED)
        self.assertEqual(doc.valid_to, D(2027, 1, 15) - datetime.timedelta(days=20))  # прострочено ще до показу
        self.assertIn("26.12.2026", doc.review_note)

    def test_bad_day(self):
        with self.assertRaises(CommandError):
            quiet("load_demo_orders", day="15.01.2027")


class AssignAfterSigningTests(TestCase):
    """Перевізник із підписаним договором призначає рейс, навіть якщо решту обсягу ще не розподілено."""

    @classmethod
    def setUpTestData(cls):
        quiet("load_demo_orders")
        cls.order = Order.objects.get(number=1048)
        offer = cls.order.offers.get(carrier__code="99000108")  # Південьтранс, 8 із 20 рейсів
        cls.allocation = orders.accept_offer(offer)
        orders.sign_contract(cls.allocation, "customer")
        orders.sign_contract(cls.allocation, "carrier")
        cls.tractor = Tractor.objects.get(plate="BH2731EK")

    def create(self):
        self.client.force_login(get_user_model().objects.get(email=PT))
        return self.client.post(reverse("api:trip-create"), {
            "allocation": self.allocation.id, "tractor": self.tractor.id, "date": self.order.date_from.isoformat(),
        }, content_type="application/json")

    def test_trip_while_order_still_published(self):
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PUBLISHED)
        r = self.create()
        self.assertEqual(r.status_code, 201, r.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PUBLISHED)  # інші пропозиції ще можна приймати

    def test_not_for_completed_or_cancelled_order(self):
        for st in (Order.Status.COMPLETED, Order.Status.CANCELLED):
            with self.subTest(status=st):
                Order.objects.filter(pk=self.order.pk).update(status=st)
                r = self.create()
                self.assertEqual(r.status_code, 400)
                self.assertIn("нові рейси не плануються", r.content.decode())


@override_settings(DEBUG=True)
class ResetDemoTests(TestCase):
    def setUp(self):
        User = get_user_model()
        quiet("load_demo_tracking")
        # оператор з поштою на .example — не чіпаємо
        self.operator = User.objects.create_superuser(email="operator@shliakh.example", password="x")
        # справжня компанія з людиною не з .example і своїм тягачем
        self.real = Company.objects.create(legal_form="ТОВ", name="Справжня", code="40000001",
                                           legal_address="м. Київ", is_carrier=True)
        self.real_user = User.objects.create_user(email="boss@real-company.ua", password="x")
        Membership.objects.create(user=self.real_user, company=self.real, position="director", is_admin=True)
        self.real_tractor = Tractor.objects.create(carrier=self.real, make_model="Volvo", plate="AA0001AA",
                                                   vin="YV2RT40A0LB000001", reg_cert_number="ААА 000001")
        # додане на репетиції: тягач у демо-перевізника й зареєстрована тестова компанія
        Tractor.objects.create(carrier=Company.objects.get(code="99000111"), make_model="Volvo FH 500",
                               plate="AE4243TO", vin="YV2RT40A0LB777002", reg_cert_number="СХЕ 900102")
        self.rehearsal = Company.objects.create(legal_form="ТОВ", name="Демо-Агрологістика", code="99000202",
                                                legal_address="м. Київ", is_carrier=True)
        rehearsal_user = User.objects.create_user(email="new.carrier@demo-agro.example", password="x")
        Membership.objects.create(user=rehearsal_user, company=self.rehearsal, position="director", is_admin=True)
        Trip.objects.filter(allocation__order__number=1042, seq=9).update(status=S.CANCELLED)

    def test_reset_keeps_operator_and_real_company(self):
        quiet("reset_demo", day=SHOW.isoformat(), yes=True)
        User = get_user_model()
        self.assertTrue(User.objects.filter(pk=self.operator.pk).exists())
        self.assertTrue(Company.objects.filter(pk=self.real.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.real_user.pk).exists())
        self.assertTrue(Tractor.objects.filter(pk=self.real_tractor.pk).exists())
        # репетиція прибрана, демо завантажено наново на день показу
        self.assertFalse(Company.objects.filter(code="99000202").exists())
        self.assertFalse(User.objects.filter(email="new.carrier@demo-agro.example").exists())
        self.assertFalse(Tractor.objects.filter(plate="AE4243TO").exists())
        # 11 демо-компаній + «Полтава-Агроінвест» (власний транспорт, load_demo_own_fleet)
        self.assertEqual(Company.objects.filter(code__startswith="99000").count(), 12)
        self.assertTrue(Trip.objects.filter(allocation__own_fleet=True, allocation__order__customer__code="99000112")
                        .exists())
        self.assertEqual(Order.objects.get(number=1042).date_from, D(2027, 1, 11))
        self.assertEqual(Trip.objects.get(allocation__order__number=1042, seq=9).status, S.LOADING)
        self.assertTrue(TripPayment.objects.exists())
        self.assertTrue(CompanyDocument.objects.filter(company__code="99000108").exists())
        self.assertTrue(Position.objects.exists())

    def test_asks_confirmation(self):
        with mock.patch("builtins.input", return_value="ні"):
            quiet("reset_demo")
        self.assertTrue(Company.objects.filter(code="99000202").exists())
        self.assertEqual(Trip.objects.get(allocation__order__number=1042, seq=9).status, S.CANCELLED)

    def test_refuses_mixed_order(self):
        """Справжня компанія замовила перевезення з демо-точки — нічого не видаляємо."""
        self.real.is_customer = True
        self.real.save()
        lp, up = Point.objects.get(company__code="99000102"), Point.objects.get(company__code="99000105")
        Order.objects.create(
            number=5001, customer=self.real, shipper=lp.company, consignee=up.company, loading_point=lp,
            unloading_point=up, cargo_type=CargoType.objects.first(), cargo_name="Кукурудза",
            cargo_price_per_t=Decimal(8000), total_t=Decimal(25), trip_t=Decimal(25), body="grain",
            date_from=D(2027, 1, 1), date_to=D(2027, 1, 2), distance_km=480,
        )
        with self.assertRaisesMessage(CommandError, "№5001"):
            quiet("reset_demo", yes=True)
        self.assertTrue(Company.objects.filter(code="99000202").exists())

    @override_settings(DEBUG=False)
    def test_only_in_debug(self):
        with self.assertRaisesMessage(CommandError, "DEBUG"):
            quiet("reset_demo", yes=True)
        self.assertTrue(Company.objects.filter(code="99000202").exists())
