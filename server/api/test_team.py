"""Колеги компанії (С-2), прийняття запрошення і правило «до акредитації — не торгувати»."""

import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from companies.models import Company, Invitation, Membership
from orders.models import Allocation, CargoType, Offer, Order
from points.models import Point

AGRO = "logist@agro-shid.example"        # замовник, адміністратор компанії
ZL = "dispatch@zernolog.example"         # перевізник, адміністратор компанії
STRONG = "Zernovoz-2027!"

User = get_user_model()


class TeamTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_companies", stdout=io.StringIO())
        cls.agro = Company.objects.get(code="99000101")
        cls.zl = Company.objects.get(code="99000109")
        cls.admin = User.objects.get(email=AGRO)
        cls.colleague = User.objects.create_user("buh@agro-shid.example", "x", first_name="Олена", last_name="Бондар")
        cls.colleague_m = Membership.objects.create(
            user=cls.colleague, company=cls.agro, position=Membership.Position.ACCOUNTANT
        )

    def setUp(self):
        cache.clear()  # лічильники захисту від перебору — з чистого аркуша

    def login(self, user):
        self.client.force_login(user if isinstance(user, User) else User.objects.get(email=user))

    def post(self, name, data=None, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    def invite(self, email="new@agro-shid.example", position="logist"):
        self.login(self.admin)
        r = self.post("team-invite", {"email": email, "position": position})
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()["path"].rsplit("/", 1)[1]

    # --- одна компанія ---

    def test_me_has_single_membership(self):
        self.login(self.colleague)
        data = self.client.get(reverse("api:me")).json()
        self.assertEqual([m["company"]["code"] for m in data["memberships"]], ["99000101"])

    # --- список колег ---

    def test_admin_sees_team_and_can_manage(self):
        self.login(self.admin)
        data = self.client.get(reverse("api:team")).json()
        self.assertTrue(data["can_manage"])
        self.assertEqual({m["email"] for m in data["members"]}, {AGRO, self.colleague.email})
        self.assertTrue(next(m for m in data["members"] if m["email"] == AGRO)["is_me"])

    def test_non_admin_sees_but_cannot_change(self):
        self.login(self.colleague)
        data = self.client.get(reverse("api:team")).json()
        self.assertFalse(data["can_manage"])
        self.assertEqual(len(data["members"]), 2)
        self.assertEqual(self.post("team-invite", {"email": "x@y.ua", "position": "logist"}).status_code, 403)
        admin_m = Membership.objects.get(user=self.admin)
        self.assertEqual(self.post("team-member-access", None, admin_m.id, "disable").status_code, 403)

    def test_other_company_sees_only_own_team(self):
        self.login(ZL)
        emails = {m["email"] for m in self.client.get(reverse("api:team")).json()["members"]}
        self.assertEqual(emails, {ZL})

    # --- запрошення ---

    def test_invite_sends_mail_and_logs(self):
        token = self.invite()
        inv = Invitation.objects.get()
        self.assertEqual(inv.token_hash, Invitation.hash(token))  # саме посилання не зберігаємо
        self.assertNotIn(token, inv.token_hash)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new@agro-shid.example"])
        self.assertIn(f"/invite/{token}", mail.outbox[0].body)
        self.assertTrue(AuditEntry.objects.filter(action="invitation_sent", company=self.agro).exists())
        self.assertAlmostEqual((inv.expires_at - timezone.now()).days, 6, delta=1)

    def test_invite_link_uses_site_url_not_request_origin(self):
        """Аудит безпеки: адреса в листі — з SITE_URL, а не з заголовка Origin запиту."""
        self.login(self.admin)
        with self.settings(SITE_URL="https://shliakh.example.ua"):
            r = self.client.post(reverse("api:team-invite"), {"email": "x@agro-shid.example", "position": "logist"},
                                 content_type="application/json", HTTP_ORIGIN="https://evil.example")
        self.assertEqual(r.status_code, 201, r.content)
        body = mail.outbox[0].body
        self.assertIn("https://shliakh.example.ua/invite/", body)
        self.assertNotIn("evil.example", body)

    def test_invite_rejects_bad_email_and_people_from_other_company(self):
        self.login(self.admin)
        self.assertEqual(self.post("team-invite", {"email": "не пошта", "position": "logist"}).status_code, 400)
        r = self.post("team-invite", {"email": ZL.upper(), "position": "logist"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("іншій компанії", r.json()["detail"])
        r = self.post("team-invite", {"email": self.colleague.email, "position": "logist"})
        self.assertIn("вже працює у вашій компанії", r.json()["detail"])

    def test_repeat_invite_replaces_previous_link(self):
        first = self.invite()
        second = self.invite()
        self.assertIsNone(Invitation.find(first))
        self.assertIsNotNone(Invitation.find(second))

    def test_accept_invitation_creates_user_and_logs_in(self):
        token = self.invite()
        self.client.logout()
        r = self.client.get(reverse("api:invitation", args=[token]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["email"], "new@agro-shid.example")
        self.assertIn("Агро-Схід", r.json()["company"])

        r = self.post("invitation-accept", {"first_name": "Іван", "last_name": "Мельник", "password": "123"}, token)
        self.assertEqual(r.status_code, 400)
        self.assertIn("password", r.json()["errors"])

        r = self.post("invitation-accept", {"first_name": "Іван", "last_name": "Мельник", "password": STRONG}, token)
        self.assertEqual(r.status_code, 200, r.content)
        user = User.objects.get(email="new@agro-shid.example")
        self.assertTrue(user.check_password(STRONG))
        m = user.memberships.get()
        self.assertEqual((m.company, m.position, m.is_admin), (self.agro, "logist", False))
        me = self.client.get(reverse("api:me")).json()  # уже в кабінеті
        self.assertEqual(me["email"], user.email)
        self.assertTrue(AuditEntry.objects.filter(action="invitation_accepted").exists())
        # посилання одноразове
        self.assertEqual(self.client.get(reverse("api:invitation", args=[token])).status_code, 404)

    def test_accept_refused_if_person_joined_other_company_meanwhile(self):
        token = self.invite("twice@example.ua")
        other = User.objects.create_user("twice@example.ua", "x")
        Membership.objects.create(user=other, company=self.zl, position="logist")
        self.client.logout()
        r = self.post("invitation-accept", {"first_name": "А", "last_name": "Б", "password": STRONG}, token)
        self.assertEqual(r.status_code, 400)
        self.assertIn("іншій компанії", r.json()["detail"])

    def test_expired_and_revoked_links_do_not_work(self):
        token = self.invite()
        Invitation.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.client.get(reverse("api:invitation", args=[token])).status_code, 404)

        token = self.invite()
        inv = Invitation.objects.get(token_hash=Invitation.hash(token))
        self.assertEqual(self.post("team-invitation-revoke", None, inv.id).status_code, 200)
        self.assertEqual(self.client.get(reverse("api:invitation", args=[token])).status_code, 404)
        self.assertTrue(AuditEntry.objects.filter(action="invitation_revoked").exists())

    def test_cannot_revoke_foreign_invitation(self):
        self.invite()
        inv = Invitation.objects.get()
        self.login(ZL)
        self.assertEqual(self.post("team-invitation-revoke", None, inv.id).status_code, 404)

    # --- вимкнення доступу ---

    def test_admin_disables_and_enables_colleague(self):
        self.login(self.admin)
        self.assertEqual(self.post("team-member-access", None, self.colleague_m.id, "disable").status_code, 200)
        self.colleague_m.refresh_from_db()
        self.assertFalse(self.colleague_m.is_active)
        self.assertTrue(AuditEntry.objects.filter(action="member_disabled").exists())

        self.login(self.colleague)
        self.assertEqual(self.client.get(reverse("api:me")).json()["memberships"], [])
        self.assertEqual(self.client.get(reverse("api:team")).status_code, 403)

        self.login(self.admin)
        self.assertEqual(self.post("team-member-access", None, self.colleague_m.id, "enable").status_code, 200)
        self.colleague_m.refresh_from_db()
        self.assertTrue(self.colleague_m.is_active)
        self.assertTrue(AuditEntry.objects.filter(action="member_enabled").exists())

    def test_admin_cannot_disable_self_or_foreign_member(self):
        self.login(self.admin)
        own = Membership.objects.get(user=self.admin)
        self.assertEqual(self.post("team-member-access", None, own.id, "disable").status_code, 400)
        foreign = Membership.objects.get(user__email=ZL)
        self.assertEqual(self.post("team-member-access", None, foreign.id, "disable").status_code, 404)
        self.assertEqual(self.post("team-member-access", None, self.colleague_m.id, "delete").status_code, 404)

    # --- посада й права адміністратора ---

    def test_admin_changes_position_and_admin_rights(self):
        self.login(self.admin)
        r = self.post("team-member-update", {"position": "logist"}, self.colleague_m.id)
        self.assertEqual(r.status_code, 200, r.content)
        self.colleague_m.refresh_from_db()
        self.assertEqual(self.colleague_m.position, "logist")
        self.assertTrue(AuditEntry.objects.filter(action="member_role_changed", company=self.agro).exists())

        self.assertEqual(self.post("team-member-update", {"position": "boss"}, self.colleague_m.id).status_code, 400)

        self.assertEqual(self.post("team-member-update", {"is_admin": True}, self.colleague_m.id).status_code, 200)
        self.colleague_m.refresh_from_db()
        self.assertTrue(self.colleague_m.is_admin)
        self.assertTrue(AuditEntry.objects.filter(action="member_admin_granted").exists())

        # тепер адміністраторів двоє — можна зняти права й із себе
        own = Membership.objects.get(user=self.admin)
        self.assertEqual(self.post("team-member-update", {"is_admin": False}, own.id).status_code, 200)
        own.refresh_from_db()
        self.assertFalse(own.is_admin)
        self.assertTrue(AuditEntry.objects.filter(action="member_admin_revoked").exists())
        self.assertFalse(self.client.get(reverse("api:team")).json()["can_manage"])
        self.assertEqual(self.post("team-member-update", {"is_admin": True}, own.id).status_code, 403)

    def test_last_admin_keeps_rights(self):
        self.login(self.admin)
        own = Membership.objects.get(user=self.admin)
        r = self.post("team-member-update", {"is_admin": False}, own.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("хоча б один активний адміністратор", r.json()["detail"])
        own.refresh_from_db()
        self.assertTrue(own.is_admin)
        # вимкнений адміністратор не рахується
        self.colleague_m.is_admin, self.colleague_m.is_active = True, False
        self.colleague_m.save()
        self.assertEqual(self.post("team-member-update", {"is_admin": False}, own.id).status_code, 400)
        self.assertEqual(self.post("team-member-dismiss", None, own.id).status_code, 400)

    def test_non_admin_cannot_change_or_dismiss(self):
        self.login(self.colleague)
        admin_m = Membership.objects.get(user=self.admin)
        self.assertEqual(self.post("team-member-update", {"position": "logist"}, admin_m.id).status_code, 403)
        self.assertEqual(self.post("team-member-update", {"is_admin": True}, self.colleague_m.id).status_code, 403)
        self.assertEqual(self.post("team-member-dismiss", None, admin_m.id).status_code, 403)
        self.assertTrue(Membership.objects.filter(pk=admin_m.pk).exists())

    def test_foreign_member_not_found(self):
        self.login(self.admin)
        foreign = Membership.objects.get(user__email=ZL)
        self.assertEqual(self.post("team-member-update", {"position": "logist"}, foreign.id).status_code, 404)
        self.assertEqual(self.post("team-member-dismiss", None, foreign.id).status_code, 404)
        foreign.refresh_from_db()
        self.assertEqual(foreign.company, self.zl)

    # --- звільнення ---

    def test_admin_dismisses_colleague(self):
        self.login(self.admin)
        self.assertEqual(self.post("team-member-dismiss", None, self.colleague_m.id).status_code, 200)
        self.assertFalse(Membership.objects.filter(pk=self.colleague_m.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.colleague.pk).exists())  # обліковий запис лишається
        self.assertTrue(AuditEntry.objects.filter(action="member_dismissed", company=self.agro).exists())
        emails = {m["email"] for m in self.client.get(reverse("api:team")).json()["members"]}
        self.assertEqual(emails, {AGRO})

    def test_admin_cannot_dismiss_self(self):
        self.login(self.admin)
        own = Membership.objects.get(user=self.admin)
        r = self.post("team-member-dismiss", None, own.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Себе звільнити не можна", r.json()["detail"])

    def test_user_without_company_gets_clear_answer(self):
        self.login(self.admin)
        self.post("team-member-dismiss", None, self.colleague_m.id)
        self.login(self.colleague)
        me = self.client.get(reverse("api:me"))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["memberships"], [])
        self.assertIn("не працюєте в жодній компанії", me.json()["notice"])
        r = self.client.get(reverse("api:team"))
        self.assertEqual(r.status_code, 403)
        self.assertIn("не працюєте в жодній компанії", r.json()["detail"])
        # працівник із вимкненим доступом бачить, що саме сталося
        Membership.objects.filter(user__email=ZL).update(is_active=False)
        self.login(ZL)
        self.assertIn("вимкнено", self.client.get(reverse("api:me")).json()["notice"])
        # у кого доступ є — без пояснень
        self.login(self.admin)
        self.assertEqual(self.client.get(reverse("api:me")).json()["notice"], "")

    def test_dismissed_person_joins_another_company(self):
        self.colleague.set_password(STRONG)
        self.colleague.save()
        # поки працює в «Агро-Схід» (навіть із вимкненим доступом) — запросити в іншу компанію не можна
        self.colleague_m.is_active = False
        self.colleague_m.save()
        self.login(ZL)
        r = self.post("team-invite", {"email": self.colleague.email, "position": "dispatcher"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("іншій компанії", r.json()["detail"])

        self.login(self.admin)
        self.post("team-member-dismiss", None, self.colleague_m.id)

        self.login(ZL)
        r = self.post("team-invite", {"email": self.colleague.email, "position": "dispatcher"})
        self.assertEqual(r.status_code, 201, r.content)
        token = r.json()["path"].rsplit("/", 1)[1]
        self.client.logout()
        self.assertTrue(self.client.get(reverse("api:invitation", args=[token])).json()["existing_account"])
        # посилання не дає змінити пароль чужого облікового запису: потрібен наявний пароль
        r = self.post("invitation-accept", {"first_name": "Х", "last_name": "Y", "password": "Інший-пароль-2027"}, token)
        self.assertEqual(r.status_code, 400)
        self.assertIn("password", r.json()["errors"])
        r = self.post("invitation-accept", {"password": STRONG}, token)
        self.assertEqual(r.status_code, 200, r.content)
        self.colleague.refresh_from_db()
        self.assertEqual((self.colleague.first_name, self.colleague.last_name), ("Олена", "Бондар"))
        m = self.colleague.memberships.get()
        self.assertEqual((m.company, m.position, m.is_admin, m.is_active), (self.zl, "dispatcher", False, True))
        me = self.client.get(reverse("api:me")).json()
        self.assertEqual([x["company"]["code"] for x in me["memberships"]], ["99000109"])

    def test_operator_account_cannot_be_invited(self):
        User.objects.create_user("operator@platform.example", "x", is_staff=True)
        self.login(self.admin)
        r = self.post("team-invite", {"email": "operator@platform.example", "position": "logist"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("оператора", r.json()["detail"])


class AccreditationRuleTests(TestCase):
    """До акредитації компанія заповнює свої дані, але не торгує."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_orders", stdout=io.StringIO())
        cls.nyva_point = Point.objects.filter(company__code="99000102").first()
        cls.terminal_point = Point.objects.filter(company__code="99000105").first()
        cls.corn = CargoType.objects.get(name="Кукурудза")

    def login(self, email):
        self.client.force_login(User.objects.get(email=email))

    def post(self, name, data=None, *args):
        return self.client.post(reverse(f"api:{name}", args=args), data or {}, content_type="application/json")

    def payload(self, **kw):
        data = {
            "shipper": self.nyva_point.company_id, "consignee": self.terminal_point.company_id,
            "loading_point": self.nyva_point.id, "unloading_point": self.terminal_point.id,
            "cargo_type": self.corn.id, "cargo_name": "Кукурудза 3 клас", "cargo_price_per_t": "8500", "total_t": "100", "trip_t": "25",
            "body": "grain", "date_from": "2026-12-28", "date_to": "2027-01-05", "rate_unit": "per_t",
            "budget_rate": "1800", "distance_km": "480",
        }
        data.update(kw)
        return data

    def set_level(self, code, level):
        Company.objects.filter(code=code).update(accreditation=level)

    def assert_blocked(self, r):
        self.assertEqual(r.status_code, 403, r.content)
        self.assertIn("після акредитації", r.json()["detail"])

    def test_customer_without_accreditation_drafts_but_cannot_publish(self):
        self.set_level("99000101", 0)
        self.login(AGRO)
        self.assert_blocked(self.post("order-create", self.payload(publish=True)))
        # чернетку можна, але відправник і одержувач — лише власна компанія (рішення 28.12.2026, Г-1)
        self.assertEqual(self.post("order-create", self.payload()).status_code, 400)
        agro = Company.objects.get(code="99000101")
        Company.objects.filter(pk=agro.pk).update(is_shipper=True, is_consignee=True)
        own = Point.objects.create(company=agro, name="Склад Агро-Схід", kind=Point.Kind.WAREHOUSE,
                                   use=Point.Use.BOTH, address="м. Полтава", lat=49.6, lng=34.5, hours="08-20",
                                   contact_name="Іван", contact_phone="+380501112233")
        port = Point.objects.create(company=agro, name="Термінал Агро-Схід", kind=Point.Kind.TERMINAL,
                                    use=Point.Use.UNLOADING, address="м. Одеса", lat=46.5, lng=30.7, hours="0-24",
                                    contact_name="Петро", contact_phone="+380501112244")
        r = self.post("order-create", self.payload(shipper=agro.id, consignee=agro.id, loading_point=own.id,
                                                   unloading_point=port.id))
        self.assertEqual(r.status_code, 201, r.content)
        self.assert_blocked(self.post("order-publish", None, r.json()["id"]))
        self.assertEqual(Order.objects.get(pk=r.json()["id"]).status, Order.Status.DRAFT)

    def test_carrier_without_accreditation_cannot_offer_or_sign(self):
        self.login(AGRO)
        order_id = self.post("order-create", self.payload(publish=True)).json()["id"]
        self.set_level("99000109", 0)
        self.login(ZL)
        self.assert_blocked(self.post("market-offer", {"rate": "1750", "trips": 2}, order_id))

        self.set_level("99000109", 2)
        self.assertEqual(self.post("market-offer", {"rate": "1750", "trips": 2}, order_id).status_code, 201)
        offer = Offer.objects.get(order_id=order_id, carrier__code="99000109")
        # замовник утратив акредитацію — не приймає пропозицію
        self.set_level("99000101", 0)
        self.login(AGRO)
        self.assert_blocked(self.post("offer-accept", None, offer.id))
        self.set_level("99000101", 2)
        self.assertEqual(self.post("offer-accept", None, offer.id).status_code, 200)
        allocation = Allocation.objects.get(order_id=order_id, carrier__code="99000109")
        self.assertEqual(self.post("allocation-sign", None, allocation.id).status_code, 200)
        # перевізник без акредитації не підписує
        self.set_level("99000109", 0)
        self.login(ZL)
        self.assert_blocked(self.post("allocation-sign", None, allocation.id))
