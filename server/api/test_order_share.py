"""Посилання на замовлення для знайомих перевізників (рішення 30.12.2026): звичайне й особисте зі ставкою,
публічна сторінка без входу, «Погоджуюсь», відкликання, строк, вільні рейси, акредитація, права."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from companies.models import Company
from fleet.models import Trailer
from market.models import OrderShareLink
from notifications.models import Notification
from orders.models import Allocation, Offer, Order

ZL_LOGIST = "logist@zernolog.example"      # перевізник: зерновози, право рішення
ZL_DISPATCH = "dispatch@zernolog.example"  # диспетчер перевізника: пропонує, але не вирішує
PT = "dispatch@pivdentrans.example"        # перевізник лише з тентом
AGRO = "logist@agro-shid.example"          # замовник

User = get_user_model()


def company_of(email) -> Company:
    return User.objects.get(email=email).memberships.get(is_active=True).company


class OrderShareTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        out = io.StringIO()
        call_command("load_demo_orders", stdout=out)
        call_command("load_demo_colleagues", stdout=out)
        call_command("load_demo_market", stdout=out)
        cls.agro = company_of(AGRO)
        cls.zl = company_of(ZL_LOGIST)
        template = Order.objects.filter(customer=cls.agro, body=Trailer.Body.GRAIN).first()
        skip = {"id", "number", "created_at", "updated_at", "status", "closed_at", "closed_by_id", "close_reason"}
        fields = {f.attname: getattr(template, f.attname) for f in Order._meta.concrete_fields if f.attname not in skip}
        fields.update(total_t=Decimal("100"), trip_t=Decimal("25"), budget_rate=Decimal("1500"),
                      rate_unit=Order.RateUnit.PER_T, status=Order.Status.PUBLISHED,
                      notes="Телефон логіста 067 000 00 00", loading_point_note="Ворота 3, Петро",
                      unloading_point_note="Пропуск на КПП")
        cls.order = Order.objects.create(**fields)  # 4 вільні рейси, без пропозицій і договорів

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def login(self, email):
        self.client.force_login(User.objects.get(email=email))

    def links_url(self, order=None):
        return reverse("api:order-share-links", args=[(order or self.order).pk])

    def personal(self, **data):
        self.login(AGRO)
        body = {"kind": "personal", "rate": "1450", "trips": 2, **data}
        r = self.client.post(self.links_url(), body, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content[:300])
        return r.json()["issued_path"].removeprefix("/o/")

    def page(self, token):
        return self.client.get(reverse("api:order-share-page", args=[token]))

    def accept(self, token):
        return self.client.post(reverse("api:order-share-accept", args=[token]), content_type="application/json")

    # --- Видача: лише замовник свого замовлення ------------------------------------------------

    def test_only_customer_issues(self):
        for email in (ZL_LOGIST, PT):
            self.login(email)
            r = self.client.post(self.links_url(), {"kind": "open"}, content_type="application/json")
            self.assertIn(r.status_code, (403, 404))
            self.assertIn(self.client.get(self.links_url()).status_code, (403, 404))
        self.assertFalse(OrderShareLink.objects.exists())

    def test_open_link_one_per_order_and_reissue(self):
        self.login(AGRO)
        r = self.client.post(self.links_url(), {"kind": "open"}, content_type="application/json")
        self.assertEqual(r.status_code, 201)
        path = r.json()["issued_path"]
        self.assertTrue(path.startswith("/o/"))
        token = path.removeprefix("/o/")
        link = OrderShareLink.objects.get()
        self.assertEqual(link.token_hash, OrderShareLink.hash(token))  # у базі лише відбиток
        self.assertNotIn(token, link.token_hash + link.salt)
        # Повторно — те саме посилання; і в стані блоку його видно для копіювання
        r = self.client.post(self.links_url(), {"kind": "open"}, content_type="application/json")
        self.assertEqual((r.status_code, r.json()["issued_path"]), (200, path))
        self.assertEqual(self.client.get(self.links_url()).json()["open"]["path"], path)
        # Перевипуск: старе перестає діяти
        r = self.client.post(self.links_url(), {"kind": "open", "reissue": True}, content_type="application/json")
        new = r.json()["issued_path"]
        self.assertNotEqual(new, path)
        self.client.logout()
        self.assertEqual(self.page(token).status_code, 410)
        self.assertEqual(self.page(new.removeprefix("/o/")).status_code, 200)
        self.assertEqual(AuditEntry.objects.filter(action="order_share_issued").count(), 2)

    def test_draft_order_cannot_be_shared(self):
        draft = Order.objects.create(**{**{f.attname: getattr(self.order, f.attname)
                                           for f in Order._meta.concrete_fields
                                           if f.attname not in {"id", "number", "status"}},
                                        "status": Order.Status.DRAFT})
        self.login(AGRO)
        r = self.client.post(self.links_url(draft), {"kind": "open"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_personal_validation(self):
        self.login(AGRO)
        post = lambda **d: self.client.post(self.links_url(), {"kind": "personal", **d},  # noqa: E731
                                            content_type="application/json")
        self.assertEqual(post(rate="1450", trips=5).status_code, 400)  # вільних лише 4
        self.assertEqual(post(rate="0", trips=1).status_code, 400)
        self.assertEqual(post(rate="1450", trips=1, days=31).status_code, 400)
        self.assertEqual(post(rate="1450", trips=1, company_code="123").status_code, 400)
        self.assertEqual(post(rate="1450", trips=1, company_code=self.agro.code).status_code, 400)
        r = post(rate="1450,50", trips=4, company_code=self.zl.code, days=7)
        self.assertEqual(r.status_code, 201, r.content[:300])
        link = OrderShareLink.objects.get(kind="personal")
        self.assertEqual((link.rate, link.trips, link.company_code), (Decimal("1450.50"), 4, self.zl.code))
        self.assertAlmostEqual(link.expires_at, timezone.now() + datetime.timedelta(days=7),
                               delta=datetime.timedelta(minutes=1))
        token = r.json()["issued_path"].removeprefix("/o/")
        self.assertEqual(link.token_hash, OrderShareLink.hash(token))
        self.assertEqual(link.path, "")  # особисте посилання повністю показується лише при створенні
        row = self.client.get(self.links_url()).json()["personal"][0]
        self.assertEqual(row["status"], "active")
        self.assertNotIn(token, str(self.client.get(self.links_url()).content))

    # --- Публічна сторінка ------------------------------------------------------------------------

    def test_public_page_hides_internal_fields(self):
        token = self.personal()
        self.client.logout()
        r = self.page(token)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIsNone(data["viewer"])
        text = r.content.decode()
        for secret in ("067 000", "Ворота 3", "Пропуск на КПП", self.agro.phone, self.agro.iban, self.agro.email,
                       self.order.loading_point.entrance_note or "немає-приміток"):
            if secret:
                self.assertNotIn(secret, text)
        o = data["order"]
        self.assertEqual(o["number"], self.order.number)
        self.assertEqual(o["customer"], str(self.agro))
        self.assertIsNone(o["budget_rate"])  # в особистому — ставка посилання, а не бюджет
        self.assertEqual(Decimal(data["offer"]["rate"]), Decimal("1450"))
        self.assertEqual(set(o["loading"]), {"name", "kind_display", "settlement"})
        self.assertEqual(r["X-Robots-Tag"], "noindex")

    def test_open_public_page_shows_budget(self):
        self.login(AGRO)
        path = self.client.post(self.links_url(), {"kind": "open"}, content_type="application/json").json()["issued_path"]
        self.client.logout()
        data = self.page(path.removeprefix("/o/")).json()
        self.assertEqual(Decimal(data["order"]["budget_rate"]), Decimal("1500"))
        self.assertIsNone(data["offer"])

    def test_bad_token_404_and_throttled(self):
        self.client.logout()
        for _ in range(30):
            self.assertEqual(self.page("nope-nope").status_code, 404)
        self.assertEqual(self.page("nope-nope").status_code, 429)

    def test_viewer_for_logged_in_carrier(self):
        self.login(AGRO)
        path = self.client.post(self.links_url(), {"kind": "open"}, content_type="application/json").json()["issued_path"]
        token = path.removeprefix("/o/")
        self.login(ZL_LOGIST)
        v = self.page(token).json()["viewer"]
        self.assertTrue(v["can_offer"])
        self.assertTrue(v["in_market"])
        self.assertEqual(v["order_id"], self.order.pk)
        # без власного зерновоза замовлення не для перевізника (субпідрядники заборонені)
        Trailer.objects.filter(carrier=company_of(PT), body=Trailer.Body.GRAIN).update(is_active=False)
        self.login(PT)
        v = self.page(token).json()["viewer"]
        self.assertFalse(v["can_offer"])
        self.assertIn("причіп", v["reason"])
        self.login(AGRO)
        self.assertTrue(self.page(token).json()["viewer"]["own_order"])

    # --- «Погоджуюсь» --------------------------------------------------------------------------

    def test_accept_creates_contract_and_is_single_use(self):
        token = self.personal()
        self.login(ZL_LOGIST)
        self.assertTrue(self.page(token).json()["viewer"]["can_accept"])
        r = self.accept(token)
        self.assertEqual(r.status_code, 200, r.content[:300])
        alloc = Allocation.objects.get(pk=r.json()["allocation"])
        self.assertEqual((alloc.carrier, alloc.trips, alloc.rate), (self.zl, 2, Decimal("1450")))
        self.assertEqual(alloc.contract_status, Allocation.ContractStatus.DRAFT)
        self.assertEqual(alloc.offer.status, Offer.Status.ACCEPTED)
        link = OrderShareLink.objects.get(kind="personal")
        self.assertEqual((link.status, link.accepted_company, link.allocation), ("accepted", self.zl, alloc))
        # Сповіщення замовнику й запис у журналі
        self.assertTrue(Notification.objects.filter(company=self.agro, kind=Notification.Kind.OFFER_ACCEPTED,
                                                    text__contains="особистим посиланням").exists())
        self.assertTrue(AuditEntry.objects.filter(action="order_share_accepted").exists())
        # Повторно — ні; сам перевізник бачить сторінку з посиланням на договір, інші — 410
        self.assertEqual(self.accept(token).status_code, 400)
        v = self.page(token).json()["viewer"]
        self.assertEqual((v["accepted_by_me"], v["allocation_id"]), (True, alloc.pk))
        self.login(PT)
        self.assertEqual(self.page(token).status_code, 410)
        # Замовник бачить у списку, хто погодився; відкликати вже не можна
        self.login(AGRO)
        row = self.client.get(self.links_url()).json()["personal"][0]
        self.assertEqual((row["status"], row["accepted_company"], row["contract_id"]), ("accepted", str(self.zl), alloc.pk))
        r = self.client.post(reverse("api:order-share-link-revoke", args=[row["id"]]))
        self.assertEqual(r.status_code, 400)

    def test_accept_replaces_own_pending_offer_and_fills_order(self):
        Offer.objects.create(order=self.order, carrier=self.zl, rate=Decimal("1600"), trips=1)
        other = Company.objects.filter(is_carrier=True).exclude(pk=self.zl.pk).exclude(pk=self.agro.pk).first()
        Offer.objects.create(order=self.order, carrier=other, rate=Decimal("1550"), trips=2)
        token = self.personal(trips=4)
        self.login(ZL_LOGIST)
        self.assertEqual(self.accept(token).status_code, 200)
        self.assertEqual(Offer.objects.get(order=self.order, carrier=self.zl, rate=Decimal("1600")).status,
                         Offer.Status.WITHDRAWN)
        self.assertEqual(Offer.objects.get(order=self.order, carrier=other).status, Offer.Status.REJECTED)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CONTRACTING)

    def test_revoked_and_expired(self):
        token = self.personal()
        self.login(AGRO)
        link = OrderShareLink.objects.get(kind="personal")
        r = self.client.post(reverse("api:order-share-link-revoke", args=[link.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["personal"][0]["status"], "revoked")
        self.assertTrue(AuditEntry.objects.filter(action="order_share_revoked").exists())
        self.login(ZL_LOGIST)
        self.assertEqual(self.page(token).status_code, 410)
        self.assertEqual(self.accept(token).status_code, 400)

        token = self.personal()
        OrderShareLink.objects.filter(revoked_at__isnull=True).update(expires_at=timezone.now() - datetime.timedelta(minutes=1))
        self.login(ZL_LOGIST)
        self.assertEqual(self.page(token).status_code, 410)
        self.assertEqual(self.accept(token).status_code, 400)
        self.assertFalse(Allocation.objects.filter(order=self.order).exists())

    def test_not_enough_free_trips(self):
        token = self.personal(trips=3)
        other = Company.objects.filter(is_carrier=True).exclude(pk=self.zl.pk).exclude(pk=self.agro.pk).first()
        Allocation.objects.create(order=self.order, carrier=other, trips=2, rate=Decimal("1500"))
        self.login(ZL_LOGIST)
        self.assertIn("вільних", self.page(token).json()["viewer"]["reason"])
        r = self.accept(token)
        self.assertEqual(r.status_code, 400)
        self.assertIn("вільних у замовленні лишилося 2", r.json()["detail"])

    def test_company_code_restriction(self):
        token = self.personal(company_code="12345678")
        self.login(ZL_LOGIST)
        self.assertIn("іншій компанії", self.page(token).json()["viewer"]["reason"])
        self.assertEqual(self.accept(token).status_code, 400)
        token = self.personal(company_code=self.zl.code)
        self.assertEqual(self.accept(token).status_code, 403)  # замовник сам не погоджується
        self.login(ZL_LOGIST)
        self.assertEqual(self.accept(token).status_code, 200)

    def test_accreditation_and_position_required(self):
        token = self.personal()
        self.login(ZL_DISPATCH)  # диспетчер не вирішує
        self.assertFalse(self.page(token).json()["viewer"]["can_accept"])
        self.assertEqual(self.accept(token).status_code, 403)
        Company.objects.filter(pk=self.zl.pk).update(accreditation=Company.Accreditation.NONE)
        self.login(ZL_LOGIST)
        v = self.page(token).json()["viewer"]
        self.assertFalse(v["can_accept"])
        self.assertIn("акредитації", v["reason"])
        self.assertEqual(self.accept(token).status_code, 403)
        self.assertFalse(Allocation.objects.filter(order=self.order).exists())

    def test_anonymous_cannot_accept(self):
        token = self.personal()
        self.client.logout()
        self.assertIn(self.accept(token).status_code, (401, 403))

    def test_open_link_cannot_be_accepted(self):
        self.login(AGRO)
        path = self.client.post(self.links_url(), {"kind": "open"}, content_type="application/json").json()["issued_path"]
        self.login(ZL_LOGIST)
        self.assertEqual(self.accept(path.removeprefix("/o/")).status_code, 400)
