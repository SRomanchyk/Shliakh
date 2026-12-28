"""Блокування оператором (ОП-2): заблокована компанія лише переглядає, заблокований користувач не входить."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from rest_framework.permissions import IsAuthenticated
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts import services as account_services
from audit.models import AuditEntry
from companies import services
from companies.models import Company
from orders.models import Offer, Order

from . import access, write_views

AGRO = "logist@agro-shid.example"        # замовник
ZL = "dispatch@zernolog.example"         # перевізник, зерновози
STRONG = "Zernovoz-2027!"

User = get_user_model()


class BlockingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=io.StringIO())
        cls.operator = User.objects.create_superuser("operator@platform.example", STRONG)
        cls.agro = Company.objects.get(code="99000101")
        cls.zl = Company.objects.get(code="99000109")

    def login(self, email):
        self.client.force_login(User.objects.get(email=email))

    def post(self, name, data=None, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    # --- сервіс і журнал ---

    def test_block_requires_reason_and_writes_journal(self):
        with self.assertRaises(Exception):
            services.block_company(self.agro, "  ", self.operator)
        services.block_company(self.agro, "Несплата комісії", self.operator)
        self.agro.refresh_from_db()
        self.assertIsNotNone(self.agro.blocked_at)
        self.assertEqual(self.agro.blocked_by, self.operator)
        services.unblock_company(self.agro, "Оплачено", self.operator)
        self.agro.refresh_from_db()
        self.assertIsNone(self.agro.blocked_at)
        actions = list(AuditEntry.objects.filter(company=self.agro).values_list("action", flat=True)[:2])
        self.assertEqual(actions, ["company_unblocked", "company_blocked"])

    # --- заблокована компанія ---

    def test_blocked_company_sees_notice_in_me(self):
        services.block_company(self.agro, "Перевірка документів", self.operator)
        self.login(AGRO)
        data = self.client.get(reverse("api:me")).json()
        self.assertEqual(len(data["memberships"]), 1)  # кабінет відкривається
        self.assertIn("Компанію заблоковано оператором: Перевірка документів", data["notice"])
        self.assertEqual(data["company_blocked"]["reason"], "Перевірка документів")
        self.assertEqual(self.client.get(reverse("api:order-list")).status_code, 200)

    def test_blocked_company_cannot_trade(self):
        order = Order.objects.filter(customer=self.agro, status=Order.Status.DRAFT).first() or \
            Order.objects.filter(customer=self.agro).first()
        services.block_company(self.agro, "Спір щодо оплати", self.operator)
        self.login(AGRO)
        r = self.post("order-publish", None, order.id)
        self.assertEqual(r.status_code, 403)
        self.assertIn("заблоковано", r.json()["detail"])
        self.assertEqual(self.post("order-create", {"cargo_name": "x"}).status_code, 403)
        self.assertEqual(self.post("team-invite", {"email": "x@agro-shid.example", "position": "logist"}).status_code, 403)

    def test_blocked_customer_orders_hidden_from_market(self):
        self.login(ZL)
        before = {o["id"] for o in self.client.get(reverse("api:market")).json()}
        agro_orders = set(Order.objects.filter(customer=self.agro).values_list("id", flat=True))
        self.assertTrue(before & agro_orders, "у демо мають бути відкриті замовлення Агро-Сходу")
        services.block_company(self.agro, "Перевірка", self.operator)
        after = {o["id"] for o in self.client.get(reverse("api:market")).json()}
        self.assertFalse(after & agro_orders)

    def test_blocked_carrier_cannot_offer_and_customer_cannot_accept_its_offer(self):
        offer = Offer.objects.filter(carrier=self.zl, status=Offer.Status.PENDING).select_related("order").first()
        self.assertIsNotNone(offer, "у демо має бути нова пропозиція Зернологістики")
        services.block_company(self.zl, "Прострочений поліс", self.operator)
        self.login(ZL)
        self.assertEqual(self.post("offer-withdraw", None, offer.id).status_code, 403)
        self.login(User.objects.filter(memberships__company=offer.order.customer).first().email)
        r = self.post("offer-accept", {}, offer.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("заблоковано", r.json()["detail"])

    def test_central_permission_blocks_any_write(self):
        """NotBlocked — центральна перевірка для всіх дій на запис (підключається в налаштуваннях DRF)."""
        services.block_company(self.agro, "Перевірка", self.operator)
        view = type("Guarded", (write_views.company_update.cls,),
                    {"permission_classes": [IsAuthenticated, access.NotBlocked]}).as_view()
        user = User.objects.get(email=AGRO)
        request = APIRequestFactory().post("/", {"phone": "+380441112233"}, format="json")
        force_authenticate(request, user=user)
        r = view(request, pk=self.agro.pk)
        self.assertEqual(r.status_code, 403)
        self.assertIn("заблоковано", str(r.data["detail"]))
        services.unblock_company(self.agro, "Перевірено", self.operator)
        request = APIRequestFactory().post("/", {"phone": "+380441112233"}, format="json")
        force_authenticate(request, user=User.objects.get(email=AGRO))
        self.assertEqual(view(request, pk=self.agro.pk).status_code, 200)

    def test_permission_allows_reading(self):
        services.block_company(self.agro, "Перевірка", self.operator)
        request = APIRequestFactory().get("/")
        request.user = User.objects.get(email=AGRO)
        self.assertTrue(access.NotBlocked().has_permission(request, None))

    # --- заблокований користувач ---

    def test_blocked_user_cannot_log_in_and_sees_reason(self):
        user = User.objects.get(email=AGRO)
        user.set_password(STRONG)
        user.save()
        account_services.block_user(user, "Підозра на злам", self.operator)
        self.client.get(reverse("api:csrf"))
        r = self.post("login", {"email": AGRO, "password": STRONG})
        self.assertEqual(r.status_code, 403)
        self.assertIn("Підозра на злам", r.json()["detail"])
        # Неправильний пароль — звичайна відповідь, про блокування не кажемо
        r = self.post("login", {"email": AGRO, "password": "wrong"})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("заблоковано", r.json()["detail"])
        account_services.unblock_user(user, "Пароль змінено", self.operator)
        self.assertEqual(self.post("login", {"email": AGRO, "password": STRONG}).status_code, 200)
        self.assertEqual(
            list(AuditEntry.objects.filter(action__startswith="user_").values_list("action", flat=True)[:2]),
            ["user_unblocked", "user_blocked"],
        )

    def test_blocked_user_session_stops_working(self):
        user = User.objects.get(email=AGRO)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("api:me")).status_code, 200)
        account_services.block_user(user, "Звільнено без передачі справ", self.operator)
        self.assertEqual(self.client.get(reverse("api:me")).status_code, 403)

    def test_operator_cannot_block_self(self):
        with self.assertRaises(Exception):
            account_services.block_user(self.operator, "тест", self.operator)

    # --- адмінка ---

    def test_admin_block_company_requires_reason_and_shows_history(self):
        self.client.force_login(self.operator)
        url = reverse("admin:companies_company_change", args=[self.agro.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        form = page.context["adminform"].form
        data = {k: v for k, v in form.initial.items() if v is not None and k in form.fields}
        data = {k: ("on" if v is True else v) for k, v in data.items() if v is not False}
        for prefix in ("documents", "memberships"):
            data.update({f"{prefix}-TOTAL_FORMS": "0", f"{prefix}-INITIAL_FORMS": "0"})
        data["block"] = "on"
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 200)  # форма з помилкою: немає причини
        self.agro.refresh_from_db()
        self.assertIsNone(self.agro.blocked_at)
        data["block_note"] = "Несплата комісії"
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, r.content[:2000])
        self.agro.refresh_from_db()
        self.assertEqual(self.agro.block_reason, "Несплата комісії")
        page = self.client.get(url)
        self.assertContains(page, "Компанію заблоковано оператором. Причина: Несплата комісії")
        journal = self.client.get(reverse("admin:audit_auditentry_changelist") + f"?company__id__exact={self.agro.pk}")
        self.assertEqual(journal.status_code, 200)
        self.assertContains(journal, "Несплата комісії")
