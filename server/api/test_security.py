"""Аудит безпеки (docs/security-audit.md): атаки «чужа компанія» на кожен маршрут API з id у адресі.

Чужак — акредитована компанія з усіма чотирма ролями й власним адміністратором, але без жодної спільної
угоди із замовленням 1042 демо-даних. Для кожного маршруту, що приймає id чужого запису (рейс, замовлення,
частина, пропозиція, документ, файл, рахунок, відгук, контрагент, сповіщення, запрошення, колега,
автопарк, точка), очікуємо «не знайдено» (404) або «заборонено» (403) — і що дані не змінилися.

Окремо — масове присвоєння: поля, яких кабінет не має змінювати (акредитація, блокування, код, ролі,
власник запису), ігноруються, навіть якщо їх передати в запиті.
"""

import datetime
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from companies.models import Company, CompanyDocument, Invitation, Membership
from fleet.models import Driver, DriverAccess, DriverAssignment, Tractor, Trailer, TrailerCoupling
from notifications.models import Notification
from orders.models import Allocation, Offer, Order
from points.models import Point
from tracking.services import share_link
from trips.models import Review, Trip, TripEvent

TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-security-")
User = get_user_model()


def _body(response) -> bytes:
    return b"".join(response.streaming_content) if response.streaming else response.content


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class ForeignCompanyAttackTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=io.StringIO())
        cls.order = Order.objects.get(number=1042)
        cls.customer = cls.order.customer
        cls.allocation = cls.order.allocations.select_related("carrier").first()
        cls.carrier = cls.allocation.carrier
        cls.trip = Trip.objects.filter(allocation=cls.allocation).first()
        cls.offer = Offer.objects.filter(order=cls.order).first() or Offer.objects.create(
            order=cls.order, carrier=cls.carrier, rate=1, trips=1)
        cls.tractor = Tractor.objects.filter(carrier=cls.carrier).first()
        cls.trailer = Trailer.objects.filter(carrier=cls.carrier).first()
        cls.driver = Driver.objects.filter(carrier=cls.carrier).first()
        cls.assignment = DriverAssignment.objects.filter(tractor__carrier=cls.carrier).first()
        cls.coupling = TrailerCoupling.objects.filter(tractor__carrier=cls.carrier).first()
        cls.point = cls.order.loading_point
        cls.event = TripEvent(trip=cls.trip, kind=TripEvent.Kind.PHOTO, at=timezone.now(), note="талон")
        cls.event.photo.save("talon.png", ContentFile(b"\x89PNG\r\n\x1a\n"))
        cls.doc = CompanyDocument(company=cls.carrier, kind=CompanyDocument._meta.get_field("kind").choices[0][0],
                                  number="1", valid_to=datetime.date(2030, 1, 1))
        cls.doc.file.save("statut.pdf", ContentFile(b"%PDF-1.4 test"))
        victim_user = Membership.objects.filter(company=cls.customer, is_active=True).first().user
        cls.member = Membership.objects.filter(company=cls.customer).first()
        cls.notification = Notification.objects.create(
            user=victim_user, company=cls.customer, kind=Notification._meta.get_field("kind").choices[0][0],
            text="чуже сповіщення", link="/cabinet")
        cls.invitation, _ = Invitation.issue(cls.customer, "new@agro.example", Membership.Position.LOGIST,
                                             victim_user)
        delivered = Trip.objects.filter(allocation__order__customer=cls.customer,
                                        status=Trip.Status.DELIVERED).first()
        cls.review = None
        if delivered:
            cls.review = Review.objects.create(trip=delivered, carrier_id=delivered.allocation.carrier_id,
                                               customer_id=cls.customer.id, author=victim_user, rating=5)
        share_link(cls.trip)

        # Чужак: усі ролі, акредитований, адміністратор своєї компанії, без спільних угод
        cls.intruder_company = Company.objects.create(
            legal_form="ТОВ", name="Чужак", code="12340000", legal_address="м. Київ",
            is_customer=True, is_carrier=True, is_shipper=True, is_consignee=True,
            accreditation=Company.Accreditation.FULL,
        )
        cls.intruder = User.objects.create_user("intruder@example.com", "x", first_name="І", last_name="Ч")
        Membership.objects.create(user=cls.intruder, company=cls.intruder_company,
                                  position=Membership.Position.DIRECTOR, is_admin=True)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.client.force_login(self.intruder)

    def call(self, method, name, *args, data=None):
        url = reverse(f"api:{name}", args=args)
        if method == "get":
            return self.client.get(url)
        return self.client.post(url, data or {}, content_type="application/json")

    def assertDenied(self, response, label):
        self.assertIn(response.status_code, (403, 404), f"{label}: {response.status_code} {_body(response)[:200]}")

    # --- Читання чужого за id ---

    def test_foreign_records_are_not_readable(self):
        t, a, o = self.trip, self.allocation, self.order
        cases = [
            ("order-detail", o.id), ("trip-detail", t.id), ("company-detail", self.customer.id),
            ("tractor-detail", self.tractor.id), ("trailer-detail", self.trailer.id),
            ("driver-detail", self.driver.id), ("point-detail", self.point.id),
            ("allocation-contract", a.id), ("trip-invoices", t.id), ("trip-invoice", t.id, "freight"),
            ("trip-invoice", t.id, "commission"), ("trip-review", t.id), ("trip-share", t.id),
            ("trip-event-photo", self.event.id), ("company-documents", self.carrier.id),
            ("company-document-file", self.doc.id), ("counterparty", self.customer.id),
            ("counterparty", self.carrier.id),
            ("tractors-scan", self.tractor.id, "reg_cert_scan"), ("drivers-scan", self.driver.id, "license_scan"),
        ]
        if self.assignment:
            cases.append(("driver-assignment-detail", self.assignment.id))
        if self.coupling:
            cases.append(("trailer-coupling-detail", self.coupling.id))
        for name, *args in cases:
            with self.subTest(name=name, args=args):
                self.assertDenied(self.call("get", name, *args), name)

    def test_foreign_records_not_in_lists(self):
        for name in ["order-list", "trip-list", "tractor-list", "trailer-list", "driver-list", "point-list",
                     "driver-assignment-list", "trailer-coupling-list"]:
            with self.subTest(name=name):
                r = self.call("get", name)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json(), [], name)
        self.assertEqual([c["id"] for c in self.call("get", "company-list").json()], [self.intruder_company.id])
        self.assertEqual(self.call("get", "counterparties").json(), [])
        self.assertEqual(self.call("get", "notifications").json()["items"], [])
        finance = self.call("get", "finance").json()
        self.assertIsNone(finance["customer"])
        self.assertIsNone(finance["carrier"])
        team = self.call("get", "team").json()
        self.assertEqual([m["email"] for m in team["members"]], [self.intruder.email])
        self.assertEqual(team["invitations"], [])

    # --- Зміна чужого за id ---

    def test_foreign_records_cannot_be_changed(self):
        t, a, o = self.trip, self.allocation, self.order
        before = (t.status, a.contract_status, o.status, self.offer.status, self.customer.iban)
        cases = [
            ("order-publish", o.id), ("order-insurance", o.id, {"insured": True, "insured_sum": "1000",
                                                                "insurer": "X", "policy_number": "1"}),
            ("offer-accept", self.offer.id), ("offer-withdraw", self.offer.id), ("allocation-sign", a.id),
            ("market-offer", o.id, {"rate": "100", "trips": 1}),
            ("trip-cancel", t.id), ("trip-step", t.id, "arrive_unloading"), ("trip-step", t.id, "sign"),
            ("trip-reserve", t.id), ("trip-review", t.id, {"rating": 1, "comment": "x"}),
            ("trip-dispute", t.id, {"reason": "other", "description": "x"}), ("trip-share", t.id),
            ("company-update", self.customer.id, {"iban": "UA213223130000026007233566001"}),
            ("company-documents", self.carrier.id),
            ("tractors-update", self.tractor.id, {"plate": "AA0000AA"}),
            ("trailers-update", self.trailer.id, {"is_active": False}),
            ("drivers-update", self.driver.id, {"phone": "+380000000000"}),
            ("point-update", self.point.id, {"name": "Зламано"}),
            ("driver-invite", self.driver.id), ("driver-revoke", self.driver.id),
            ("team-invitation-revoke", self.invitation.id),
            ("team-member-update", self.member.id, {"is_admin": True}),
            ("team-member-dismiss", self.member.id), ("team-member-access", self.member.id, "disable"),
            ("notification-read", self.notification.id),
        ]
        if self.assignment:
            cases.append(("driver-assignments-update", self.assignment.id, {"note": "x"}))
        if self.coupling:
            cases.append(("trailer-couplings-update", self.coupling.id, {"note": "x"}))
        for name, *rest in cases:
            data = rest.pop() if rest and isinstance(rest[-1], dict) else None
            with self.subTest(name=name, args=rest):
                self.assertDenied(self.call("post", name, *rest, data=data), name)
        t.refresh_from_db(), a.refresh_from_db(), o.refresh_from_db(), self.offer.refresh_from_db()
        self.customer.refresh_from_db()
        self.assertEqual((t.status, a.contract_status, o.status, self.offer.status, self.customer.iban), before)
        self.assertFalse(o.insured and o.policy_number == "1")
        self.notification.refresh_from_db()
        self.assertIsNone(self.notification.read_at)
        self.invitation.refresh_from_db()
        self.assertIsNone(self.invitation.revoked_at)
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)
        self.point.refresh_from_db()
        self.assertNotEqual(self.point.name, "Зламано")

    def test_foreign_review_is_neither_visible_nor_editable(self):
        if self.review is None:
            self.skipTest("у демо-даних немає доставленого рейсу")
        r = self.call("post", "trip-review", self.review.trip_id, data={"rating": 1, "comment": "x"})
        self.assertDenied(r, "trip-review")
        r = self.call("post", "review-reply", self.review.id, data={"text": "чужа відповідь"})
        self.assertDenied(r, "review-reply")
        self.review.refresh_from_db()
        self.assertEqual(self.review.rating, 5)

    # --- Створення з чужими id у тілі запиту ---

    def test_create_with_foreign_ids_in_body(self):
        cases = [
            ("trip-create", {"allocation": self.allocation.id, "tractor": self.tractor.id,
                             "date": str(self.order.date_from)}),
            ("order-create", {"customer": self.customer.id, "cargo_name": "x"}),
            ("tractors-create", {"carrier": self.carrier.id, "plate": "AA1111AA"}),
            ("point-create", {"company": self.customer.id, "name": "x"}),
            ("driver-assignments-create", {"tractor": self.tractor.id, "driver": self.driver.id,
                                           "date_from": "2027-01-01"}),
            ("trailer-couplings-create", {"tractor": self.tractor.id, "trailer": self.trailer.id,
                                          "date_from": "2027-01-01"}),
        ]
        for name, data in cases:
            with self.subTest(name=name):
                r = self.call("post", name, data=data)
                # 400 — «оберіть зі свого автопарку» (чужий тягач для користувача не існує)
                self.assertIn(r.status_code, (400, 403, 404), f"{name}: {r.status_code} {r.content[:200]}")
        self.assertFalse(Tractor.objects.filter(plate="AA1111AA").exists())
        self.assertFalse(Order.objects.filter(customer=self.customer, cargo_name="x").exists())
        self.assertFalse(Point.objects.filter(company=self.customer, name="x").exists())

    # --- Масове присвоєння: поля, яких кабінет не змінює ---

    def test_company_update_ignores_protected_fields(self):
        c = self.intruder_company
        Company.objects.filter(pk=c.pk).update(accreditation=Company.Accreditation.NONE)
        r = self.call("post", "company-update", c.id, data={
            "accreditation": 3, "blocked_at": None, "block_reason": "", "code": "99999999",
            "is_carrier": False, "phone": "+380441234567",
        })
        self.assertEqual(r.status_code, 200, r.content)
        c.refresh_from_db()
        self.assertEqual(c.accreditation, Company.Accreditation.NONE)
        self.assertEqual(c.code, "12340000")
        self.assertTrue(c.is_carrier)
        self.assertEqual(c.phone, "+380441234567")

    def test_blocked_company_cannot_unblock_itself(self):
        Company.objects.filter(pk=self.intruder_company.pk).update(blocked_at=timezone.now(), block_reason="тест")
        r = self.call("post", "company-update", self.intruder_company.id, data={"blocked_at": None})
        self.assertEqual(r.status_code, 403)
        self.intruder_company.refresh_from_db()
        self.assertIsNotNone(self.intruder_company.blocked_at)

    def test_own_records_cannot_be_moved_to_another_owner(self):
        own_point = Point.objects.create(
            company=self.intruder_company, name="Мій склад", kind=Point._meta.get_field("kind").choices[0][0],
            use=Point.Use.BOTH, address="м. Київ", lat="50.45", lng="30.52", hours="08:00–18:00",
            contact_name="Іван", contact_phone="+380441234567",
        )
        r = self.call("post", "point-update", own_point.id, data={"company": self.customer.id, "name": "Склад"})
        self.assertEqual(r.status_code, 200, r.content)
        own_point.refresh_from_db()
        self.assertEqual(own_point.company_id, self.intruder_company.id)

    def test_order_create_ignores_status_and_creator(self):
        r = self.call("post", "order-create", data={"status": Order.Status.COMPLETED, "created_by": 1,
                                                    "number": 1})
        # Чернетка без полів — 400 від перевірок моделі; головне — статус і номер не з запиту
        if r.status_code == 201:
            order = Order.objects.get(pk=r.json()["id"])
            self.assertEqual(order.status, Order.Status.DRAFT)
            self.assertEqual(order.created_by, self.intruder)
        else:
            self.assertEqual(r.status_code, 400)
        self.assertFalse(Order.objects.filter(customer=self.intruder_company, status=Order.Status.COMPLETED).exists())

    def test_team_update_cannot_reach_other_company(self):
        r = self.call("post", "team-member-update", self.member.id, data={"is_admin": True})
        self.assertEqual(r.status_code, 404)

    # --- Водій: лише свої рейси ---

    def test_driver_token_sees_only_own_trips(self):
        self.client.logout()
        other = (Trip.objects.exclude(driver=self.trip.driver).exclude(driver__isnull=True)
                 .exclude(driver__carrier=self.trip.driver.carrier).first()
                 or Trip.objects.exclude(driver=self.trip.driver).exclude(driver__isnull=True).first())
        token = DriverAccess.issue(other.driver)
        url = reverse("api:driver-step", args=[token, self.trip.id, "delay"])
        r = self.client.post(url, {"minutes": 10, "reason": "x"}, content_type="application/json")
        self.assertEqual(r.status_code, 404)
        home = self.client.get(reverse("api:driver-home", args=[token])).json()
        self.assertNotIn(self.trip.id, [t["id"] for t in home["trips"] + home["recent"]])
