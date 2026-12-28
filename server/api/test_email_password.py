"""Підтвердження пошти (П-4): лист, токен, обмеження частоти, акредитація."""

import re
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import email_flows
from audit.models import AuditEntry
from companies import services as company_services
from companies.models import Company

from .test_registration import payload

SITE = "https://shliakh.test"


def link_token(message, page: str) -> str:
    m = re.search(rf"{re.escape(SITE)}/{page}/(\S+)", message.body)
    assert m, message.body
    return m.group(1)


@override_settings(SITE_URL=SITE)
class EmailFlowBase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = self.client_class(enforce_csrf_checks=True)

    def csrf(self, client=None):
        client = client or self.client
        client.get(reverse("api:csrf"))
        return {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value}

    def post(self, name, data=None, client=None):
        client = client or self.client
        return client.post(reverse(f"api:{name}"), data or {}, content_type="application/json", **self.csrf(client))

    def register(self):
        r = self.post("register", payload())
        self.assertEqual(r.status_code, 201, r.content)
        return r


class EmailVerificationTests(EmailFlowBase):
    def test_registration_sends_link_and_user_is_unverified(self):
        r = self.register()
        self.assertTrue(r.json()["verification_sent"])
        self.assertEqual(r.json()["email"], "Boss@test-carrier.test")
        user = get_user_model().objects.get(email__iexact="boss@test-carrier.test")
        self.assertFalse(user.email_verified)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Підтвердьте пошту", mail.outbox[0].subject)
        self.assertIn("«Шлях»", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, [user.email])
        # Людина вже в кабінеті й бачить, що пошту не підтверджено
        self.assertIs(self.client.get(reverse("api:me")).json()["email_verified"], False)

        token = link_token(mail.outbox[0], "verify-email")
        anonymous = self.client_class(enforce_csrf_checks=True)  # посилання працює й без входу
        r = self.post("verify-email", {"token": token}, client=anonymous)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json(), {"ok": True, "already": False, "email": user.email})
        user.refresh_from_db()
        self.assertTrue(user.email_verified)
        self.assertTrue(AuditEntry.objects.filter(action="email_verified").exists())
        self.assertIs(self.client.get(reverse("api:me")).json()["email_verified"], True)
        # Повторне відкриття того самого листа — не помилка
        self.assertTrue(self.post("verify-email", {"token": token}).json()["already"])

    def test_users_created_other_ways_are_verified(self):
        """Демо, оператор (create_user / createsuperuser), запрошені колеги — пошта вважається підтвердженою."""
        User = get_user_model()
        self.assertTrue(User.objects.create_user("demo@x.example", "x").email_verified)
        self.assertTrue(User.objects.create_superuser("op@x.test", "x").email_verified)
        self.assertTrue(User(email="invited@x.test").email_verified)

    def test_bad_expired_and_stale_tokens(self):
        self.register()
        token = link_token(mail.outbox[0], "verify-email")
        r = self.post("verify-email", {"token": token[:-3] + "abc"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("недійсне", r.json()["detail"])
        with mock.patch.object(email_flows, "VERIFY_MAX_AGE", -1):
            r = self.post("verify-email", {"token": token})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.json()["expired"])
        # Пошту змінили — старе посилання вже не підтверджує нову адресу
        get_user_model().objects.filter(email__iexact="boss@test-carrier.test").update(email="other@test-carrier.test")
        self.assertEqual(self.post("verify-email", {"token": token}).status_code, 400)
        self.assertFalse(get_user_model().objects.get(email="other@test-carrier.test").email_verified)

    def test_invalid_tokens_are_throttled(self):
        for _ in range(20):
            self.post("verify-email", {"token": "nope"})
        self.assertEqual(self.post("verify-email", {"token": "nope"}).status_code, 429)

    def test_resend_is_limited(self):
        anonymous = self.client_class(enforce_csrf_checks=True)
        self.assertEqual(self.post("verify-email-resend", client=anonymous).status_code, 403)
        self.register()
        for _ in range(3):
            r = self.post("verify-email-resend")
            self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(mail.outbox), 4)
        r = self.post("verify-email-resend")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Лист уже надіслано", r.json()["detail"])
        self.assertEqual(len(mail.outbox), 4)

    def test_resend_when_already_verified(self):
        self.register()
        self.post("verify-email", {"token": link_token(mail.outbox[0], "verify-email")})
        r = self.post("verify-email-resend")
        self.assertEqual(r.status_code, 400)
        self.assertIn("вже підтверджено", r.json()["detail"])

    def test_no_accreditation_until_admin_email_verified(self):
        self.register()
        company = Company.objects.get(code="12345678")
        operator = get_user_model().objects.create_superuser("operator@shliakh.test", "x-Strong-123")
        with self.assertRaisesMessage(ValidationError, "не підтвердив пошту"):
            company_services.set_accreditation(company, Company.Accreditation.BASIC, operator)
        company.refresh_from_db()
        self.assertEqual(company.accreditation, Company.Accreditation.NONE)

        self.post("verify-email", {"token": link_token(mail.outbox[0], "verify-email")})
        company_services.set_accreditation(company, Company.Accreditation.DOCS, operator)
        company.refresh_from_db()
        self.assertEqual(company.accreditation, Company.Accreditation.DOCS)

        # Знизити можна завжди, навіть якщо пошта знову стала непідтвердженою
        get_user_model().objects.filter(email__iexact="boss@test-carrier.test").update(email_verified=False)
        company_services.set_accreditation(company, Company.Accreditation.NONE, operator)
        company.refresh_from_db()
        self.assertEqual(company.accreditation, Company.Accreditation.NONE)
