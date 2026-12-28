"""Автозаповнення з ЄДР (П-4, С-1) і «Перевірити в ЄДР» в адмінці. Без справжніх запитів."""

import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from companies.models import Company
from fleet.tests import carrier
from integrations import registry
from integrations.test_registry import EXPRESS_EXAMPLE, USR_EXAMPLE, FakeResponse

User = get_user_model()
STRONG = "Zernovoz-2027!"
CLEAN_ENV = {"INTEGRATION_REGISTRY_BACKEND": "", "YOUSCORE_API_KEY": "", "YOUSCORE_API_URL": "", "YOUSCORE_TIMEOUT": ""}


def urlopen(*results):
    return mock.patch("integrations.registry.urllib.request.urlopen", side_effect=list(results))


class LookupApiTests(TestCase):
    url = reverse("api:registry-lookup")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        patcher = mock.patch.dict(os.environ, CLEAN_ENV)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, code, ip="10.0.0.1"):
        return self.client.get(self.url, {"code": code}, REMOTE_ADDR=ip)

    def test_stub_answers_quietly_without_login(self):
        r = self.get("12345678")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {
            "connected": False, "status": "not_connected", "provider": "stub",
            "message": "Автозаповнення з ЄДР ще не підключено — заповніть вручну.", "company": None,
        })

    @override_settings(INTEGRATION_REGISTRY_BACKEND="youscore")
    def test_missing_key_is_not_leaked(self):
        r = self.get("12345678")
        self.assertFalse(r.json()["connected"])
        self.assertNotIn("YOUSCORE_API_KEY", r.content.decode())

    def test_bad_code_is_400(self):
        r = self.get("12 34")
        self.assertEqual(r.status_code, 400)
        self.assertIn("8 цифр", r.json()["errors"]["code"][0])

    @override_settings(INTEGRATION_REGISTRY_BACKEND="youscore", YOUSCORE_API_KEY="test-not-a-key")
    def test_found_company(self):
        with urlopen(FakeResponse(200, USR_EXAMPLE)):
            r = self.get("3619 2037")
        data = r.json()
        self.assertTrue(data["connected"])
        self.assertEqual(data["status"], "found")
        self.assertEqual(data["company"]["name"], "Ю-КОНТРОЛ")
        self.assertEqual(data["company"]["legal_form_code"], "ТОВ")
        self.assertEqual(data["company"]["state_label"], "зареєстровано")
        self.assertEqual(data["company"]["director"], "МІЛЬМАН СЕРГІЙ АРКАДІЙОВИЧ")
        self.assertNotIn("extra", data["company"])

    @override_settings(INTEGRATION_REGISTRY_BACKEND="youscore", YOUSCORE_API_KEY="test-not-a-key")
    def test_service_failure_is_soft(self):
        with urlopen(OSError("down")):
            r = self.get("12345678")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "error")
        self.assertTrue(r.json()["message"])

    def test_anonymous_limited_by_ip(self):
        for _ in range(10):
            self.assertEqual(self.get("12345678").status_code, 200)
        r = self.get("12345678")
        self.assertEqual(r.status_code, 429)
        self.assertIn("ЄДР", r.json()["detail"])
        self.assertEqual(self.get("12345678", ip="10.0.0.2").status_code, 200)  # інша адреса — свій лічильник

    def test_wrong_codes_do_not_use_the_limit(self):
        for _ in range(15):
            self.get("bad")
        self.assertEqual(self.get("12345678").status_code, 200)

    def test_logged_in_user_has_own_limit(self):
        user = User.objects.create_user("logist@lookup.example", STRONG)
        self.client.force_login(user)
        for _ in range(30):
            self.assertEqual(self.get("12345678").status_code, 200)
        self.assertEqual(self.get("12345678").status_code, 429)


class AdminRegistryCheckTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = User.objects.create_superuser("operator@platform.example", STRONG)
        cls.company = carrier(code="36192037", name="Ю-Контрол")

    def setUp(self):
        cache.clear()
        patcher = mock.patch.dict(os.environ, CLEAN_ENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.url = reverse("admin:companies_company_registry_check", args=[self.company.pk])

    def test_change_form_has_button_but_makes_no_request(self):
        self.client.force_login(self.operator)
        with urlopen() as opened:
            r = self.client.get(reverse("admin:companies_company_change", args=[self.company.pk]))
        self.assertContains(r, "Перевірити в ЄДР")
        self.assertContains(r, self.url)
        opened.assert_not_called()

    def test_stub_says_not_connected(self):
        self.client.force_login(self.operator)
        r = self.client.get(self.url)
        self.assertContains(r, "ще не підключено")

    @override_settings(INTEGRATION_REGISTRY_BACKEND="youscore", YOUSCORE_API_KEY="test-not-a-key")
    def test_shows_registry_data_and_risks_without_saving(self):
        self.client.force_login(self.operator)
        before = Company.objects.values().get(pk=self.company.pk)
        with urlopen(FakeResponse(200, USR_EXAMPLE), FakeResponse(200, EXPRESS_EXAMPLE)):
            r = self.client.get(self.url)
        self.assertContains(r, "МІЛЬМАН СЕРГІЙ АРКАДІЙОВИЧ")
        self.assertContains(r, "зареєстровано")
        self.assertContains(r, "не збігається")     # адреса в картці інша
        self.assertContains(r, "Податковий борг")
        self.assertContains(r, "Є санкції")
        self.assertEqual(Company.objects.values().get(pk=self.company.pk), before)

    def test_only_staff(self):
        user = User.objects.create_user("logist@lookup.example", STRONG)
        self.client.force_login(user)
        r = self.client.get(self.url)
        self.assertNotEqual(r.status_code, 200)

    def test_risk_helper_for_stub(self):
        self.assertEqual(registry.check_company_risks("36192037").status, registry.NOT_CONNECTED)
