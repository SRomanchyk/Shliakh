"""Хвиля Г-1, безпека доступу (рішення 28.12.2026): вхід на 7 днів, довідник відправників і одержувачів
лише для акредитованих, сповіщення звільненого чи вимкненого працівника ховаються."""

import io

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from companies.models import Company, Membership
from notifications.models import Notification
from notifications.services import notify

User = get_user_model()
PASSWORD = "Zernovoz-2027!"


class SessionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_companies", stdout=io.StringIO())
        cls.agro = Company.objects.get(code="99000101")
        cls.user = User.objects.create_user("session@agro-shid.example", PASSWORD)
        Membership.objects.create(user=cls.user, company=cls.agro, position=Membership.Position.LOGIST)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def login(self, client=None):
        client = client or self.client
        r = client.post(reverse("api:login"), {"email": self.user.email, "password": PASSWORD},
                        content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        return client

    def test_login_lasts_seven_days(self):
        self.assertEqual(settings.SESSION_COOKIE_AGE, 7 * 24 * 60 * 60)
        self.assertFalse(settings.SESSION_EXPIRE_AT_BROWSER_CLOSE)
        self.login()
        cookie = self.client.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(int(cookie["max-age"]), 7 * 24 * 60 * 60)
        session = Session.objects.get(session_key=cookie.value)
        age = (session.expire_date - session.expire_date.now(tz=session.expire_date.tzinfo)).total_seconds()
        self.assertAlmostEqual(age, 7 * 24 * 60 * 60, delta=60)

    def test_logout_closes_session_for_good(self):
        self.login()
        key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        self.assertEqual(self.client.get(reverse("api:me")).status_code, 200)
        self.assertEqual(self.client.post(reverse("api:logout")).status_code, 200)
        self.assertFalse(Session.objects.filter(session_key=key).exists())
        # Той самий кукі, підставлений знову (вкрадений чи збережений), не відкриває кабінет
        replay = self.client_class()
        replay.cookies[settings.SESSION_COOKIE_NAME] = key
        self.assertEqual(replay.get(reverse("api:me")).status_code, 403)

    def test_password_change_closes_other_sessions(self):
        """Будь-яка зміна пароля (за посиланням із листа чи оператором в адмінці) завершує старі входи."""
        other = self.login(self.client_class())
        self.assertEqual(other.get(reverse("api:me")).status_code, 200)
        self.user.set_password("Nove-Haslo-2027!")
        self.user.save()
        self.assertEqual(other.get(reverse("api:me")).status_code, 403)

    def test_disabled_user_cannot_log_in_and_is_logged_out(self):
        other = self.login(self.client_class())
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(other.get(reverse("api:me")).status_code, 403)
        r = self.client.post(reverse("api:login"), {"email": self.user.email, "password": PASSWORD},
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)

    @override_settings(SESSION_COOKIE_AGE=60)
    def test_age_comes_from_setting(self):
        self.login()
        self.assertEqual(int(self.client.cookies[settings.SESSION_COOKIE_NAME]["max-age"]), 60)


class PartiesCatalogTests(TestCase):
    """Відправники й одержувачі з кодами й точками — лише акредитованим компаніям."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_companies", stdout=io.StringIO())
        call_command("load_demo_points", stdout=io.StringIO())
        cls.agro = Company.objects.get(code="99000101")
        cls.user = User.objects.get(email="logist@agro-shid.example")

    def test_accredited_company_sees_parties(self):
        Company.objects.filter(pk=self.agro.pk).update(accreditation=Company.Accreditation.BASIC)
        self.client.force_login(self.user)
        r = self.client.get(reverse("api:catalog-parties"))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["shippers"])
        self.assertTrue(r.json()["consignees"])

    def test_not_accredited_company_gets_403_with_explanation(self):
        Company.objects.filter(pk=self.agro.pk).update(accreditation=Company.Accreditation.NONE)
        self.client.force_login(self.user)
        r = self.client.get(reverse("api:catalog-parties"))
        self.assertEqual(r.status_code, 403)
        self.assertIn("акредитації", r.json()["detail"])
        # Загальні довідники (вид вантажу, кузови) — далі для всіх, але без відправників і одержувачів
        data = self.client.get(reverse("api:catalog")).json()
        self.assertTrue(data["cargo_types"])
        self.assertNotIn("shippers", data)
        self.assertNotIn("consignees", data)

    def test_user_without_company_gets_403(self):
        self.client.force_login(User.objects.create_user("nobody@test.example", PASSWORD))
        self.assertEqual(self.client.get(reverse("api:catalog-parties")).status_code, 403)

    def test_anonymous_gets_403(self):
        self.assertEqual(self.client.get(reverse("api:catalog-parties")).status_code, 403)


class DismissedWorkerNotificationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_companies", stdout=io.StringIO())
        cls.agro = Company.objects.get(code="99000101")
        cls.worker = User.objects.create_user("worker@agro-shid.example", PASSWORD)
        cls.membership = Membership.objects.create(user=cls.worker, company=cls.agro,
                                                   position=Membership.Position.LOGIST)

    def items(self):
        r = self.client.get(reverse("api:notifications"))
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_active_worker_sees_own_notifications(self):
        notify(self.agro, Notification.Kind.TRIP_PROGRESS, "Рейс ТТН 1 в дорозі")
        self.client.force_login(self.worker)
        data = self.items()
        self.assertEqual(data["unread"], 1)
        self.assertEqual(len(data["items"]), 1)

    def test_disabled_membership_hides_old_and_gets_no_new(self):
        notify(self.agro, Notification.Kind.TRIP_PROGRESS, "Рейс ТТН 1 в дорозі")
        Membership.objects.filter(pk=self.membership.pk).update(is_active=False)
        created = notify(self.agro, Notification.Kind.TRIP_PROGRESS, "Рейс ТТН 2 в дорозі")
        self.assertNotIn(self.worker, [n.user for n in created])
        self.client.force_login(self.worker)
        data = self.items()
        self.assertEqual((data["unread"], data["items"]), (0, []))
        self.assertEqual(self.client.get(reverse("api:notifications-unread")).json()["unread"], 0)
        old = Notification.objects.get(user=self.worker)
        self.assertEqual(self.client.post(reverse("api:notification-read", args=[old.pk])).status_code, 404)

    def test_dismissed_worker_sees_nothing(self):
        notify(self.agro, Notification.Kind.TRIP_PROGRESS, "Рейс ТТН 1 в дорозі")
        Membership.objects.filter(pk=self.membership.pk).delete()
        self.client.force_login(self.worker)
        self.assertEqual(self.items()["items"], [])

    def test_disabled_account_gets_no_new(self):
        User.objects.filter(pk=self.worker.pk).update(is_active=False)
        created = notify(self.agro, Notification.Kind.TRIP_PROGRESS, "Рейс ТТН 3 в дорозі")
        self.assertNotIn(self.worker.pk, [n.user_id for n in created])
