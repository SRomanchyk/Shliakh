"""Реєстрація компанії (П-4): компанія + перший користувач-адміністратор + вхід, в одній транзакції."""

import copy

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditEntry
from companies.models import Company, Membership

PASSWORD = "test-only-Reg-2026!"
IBAN = "UA623052990000000000000000000"  # вигаданий, але з правильною контрольною сумою

VALID = {
    "company": {
        "legal_form": "ТОВ",
        "name": "Тест-Перевезення",
        "code": "12345678",
        "is_vat_payer": True,
        "vat_number": "123456789012",
        "legal_address": "м. Київ, вул. Тестова, 1",
        "phone": "+380000000000",
        "email": "office@test-carrier.test",
        "iban": IBAN,
        "is_carrier": True,
    },
    "user": {
        "email": "Boss@Test-Carrier.test",
        "last_name": "Тестенко",
        "first_name": "Іван",
        "phone": "+380000000001",
        "password": PASSWORD,
    },
}


def payload(**changes):
    """VALID з правками: payload(company__code="1", user__password="")."""
    data = copy.deepcopy(VALID)
    for key, value in changes.items():
        part, field = key.split("__", 1)
        data[part][field] = value
    return data


class RegistrationTests(TestCase):
    def setUp(self):
        cache.clear()  # лічильники захисту від перебору — з чистого аркуша
        self.client = self.client_class(enforce_csrf_checks=True)

    def csrf(self):
        self.client.get(reverse("api:csrf"))
        return {"HTTP_X_CSRFTOKEN": self.client.cookies["csrftoken"].value}

    def register(self, data, with_csrf=True):
        headers = self.csrf() if with_csrf else {}
        return self.client.post(reverse("api:register"), data, content_type="application/json", **headers)

    def test_creates_company_admin_and_logs_in(self):
        r = self.register(VALID)
        self.assertEqual(r.status_code, 201, r.content)

        company = Company.objects.get(code="12345678")
        self.assertEqual(company.accreditation, Company.Accreditation.NONE)
        self.assertEqual(company.roles, ["перевізник"])
        self.assertEqual(company.iban, IBAN)

        user = get_user_model().objects.get(email__iexact="boss@test-carrier.test")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertFalse(user.is_staff)
        m = Membership.objects.get(user=user)
        self.assertEqual((m.company, m.position, m.is_admin, m.is_active), (company, "director", True, True))

        me = self.client.get(reverse("api:me"))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], user.email)

        entry = AuditEntry.objects.get(action="company_registered")
        self.assertEqual((entry.user, entry.company), (user, company))

    def test_requires_csrf(self):
        r = self.register(VALID, with_csrf=False)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Company.objects.exists())

    def test_taken_code_and_email_are_field_errors(self):
        self.assertEqual(self.register(VALID).status_code, 201)
        self.client.post(reverse("api:logout"), **self.csrf())
        r = self.register(payload(user__email="boss@TEST-carrier.test", company__code="12 345 678"))
        self.assertEqual(r.status_code, 400)
        errors = r.json()["errors"]
        self.assertIn("уже зареєстрована", errors["company.code"][0])
        self.assertIn("вже є", errors["user.email"][0])
        self.assertEqual(Company.objects.count(), 1)

    def test_needs_a_role(self):
        r = self.register(payload(company__is_carrier=False))
        self.assertEqual(r.status_code, 400)
        self.assertIn("company.roles", r.json()["errors"])

    def test_validates_requisites(self):
        r = self.register(payload(company__code="123", company__iban="UA00123", company__legal_address=""))
        errors = r.json()["errors"]
        self.assertEqual(r.status_code, 400)
        self.assertIn("company.code", errors)
        self.assertIn("company.iban", errors)
        self.assertIn("company.legal_address", errors)

    def test_vat_number_needed_only_for_vat_payer(self):
        r = self.register(payload(company__vat_number=""))
        self.assertIn("company.vat_number", r.json()["errors"])
        r = self.register(payload(company__is_vat_payer=False, company__vat_number="999"))
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Company.objects.get().vat_number, "")

    def test_weak_password_and_missing_name(self):
        r = self.register(payload(user__password="12345", user__first_name=""))
        errors = r.json()["errors"]
        self.assertEqual(r.status_code, 400)
        self.assertIn("user.password", errors)
        self.assertIn("user.first_name", errors)

    def test_nothing_saved_on_error(self):
        self.register(payload(user__password="1"))
        self.assertFalse(Company.objects.exists())
        self.assertFalse(get_user_model().objects.exists())

    def test_logged_in_user_cannot_register_another_company(self):
        self.assertEqual(self.register(VALID).status_code, 201)
        r = self.register(payload(company__code="87654321", user__email="other@test-carrier.test"))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Company.objects.count(), 1)
