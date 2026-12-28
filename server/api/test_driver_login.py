"""П-5. Вхід водія за номером телефону й кодом з SMS (fleet/login.py, api/driver_views.py)."""

import datetime
import re

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from fleet.login import AMBIGUOUS_TEXT, normalize_phone
from fleet.models import DriverAccess, DriverLoginCode
from fleet.tests import carrier, driver
from integrations.sms import StubSms

PHONE = "+380671234567"


class OutboxSms(StubSms):
    """Як справжній шлюз (SMS «доходять»), але текст лише в пам'яті: з ним вхід за кодом увімкнено."""

    name = "test-outbox"
    delivers = True


REAL_SMS = "api.test_driver_login.OutboxSms"


@override_settings(INTEGRATION_SMS_BACKEND=REAL_SMS)
class DriverLoginTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.carrier = carrier()
        cls.driver = driver(cls.carrier)
        cls.driver.phone = "+38 (067) 123-45-67"  # у картці — як записав диспетчер
        cls.driver.save()

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        StubSms.outbox.clear()

    def ask(self, phone=PHONE, ip="10.0.0.1"):
        return self.client.post(reverse("api:driver-login-request"), {"phone": phone},
                                content_type="application/json", REMOTE_ADDR=ip)

    def verify(self, code, phone=PHONE, ip="10.0.0.1"):
        return self.client.post(reverse("api:driver-login-verify"), {"phone": phone, "code": code},
                                content_type="application/json", REMOTE_ADDR=ip)

    def last_code(self) -> str:
        phone, text = StubSms.outbox[-1]
        return re.search(r"\b(\d{6})\b", text).group(1)

    def wrong(self, code):
        return "000000" if code != "000000" else "111111"

    # --- Номер ---------------------------------------------------------------------------------

    def test_phone_normalization(self):
        for raw in ("+380671234567", "380671234567", "0671234567", "067 123 45 67", "+38 (067) 123-45-67",
                    "80671234567", "671234567"):
            self.assertEqual(normalize_phone(raw), PHONE, raw)
        for raw in ("", "12345", "+1 202 555 0101", "06712345678", "000000000"):
            self.assertIsNone(normalize_phone(raw), raw)
        r = self.ask("12345")
        self.assertEqual(r.status_code, 400)
        self.assertIn("phone", r.json())

    # --- Успішний вхід -------------------------------------------------------------------------

    def test_successful_login(self):
        r = self.ask("067 123 45 67")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(StubSms.outbox), 1)
        phone, text = StubSms.outbox[0]
        self.assertEqual(phone, PHONE)
        self.assertIn("Шлях", text)
        code = self.last_code()
        # Код у базі — лише відбиток
        entry = DriverLoginCode.objects.get(phone=PHONE)
        self.assertNotIn(code, entry.code_hash)
        self.assertEqual(entry.driver, self.driver)

        r = self.verify(code)
        self.assertEqual(r.status_code, 200, r.content)
        path = r.json()["path"]
        self.assertTrue(path.startswith("/d/"))
        token = path.removeprefix("/d/")
        acc = DriverAccess.objects.get(driver=self.driver)
        self.assertEqual(acc.method, DriverAccess.Method.SMS)
        self.assertEqual(acc.token_hash, DriverAccess.hash(token))
        self.assertGreater(acc.expires_at, timezone.now() + datetime.timedelta(days=29))
        home = self.client.get(reverse("api:driver-home", args=[token]))
        self.assertEqual(home.status_code, 200)
        self.assertEqual(home.json()["driver"]["name"], self.driver.full_name)
        # Код одноразовий
        self.assertEqual(self.verify(code).status_code, 400)

    def test_sms_login_replaces_dispatcher_link(self):
        old = DriverAccess.issue(self.driver)
        self.ask()
        self.verify(self.last_code())
        self.assertIsNone(DriverAccess.find(old))

    def test_new_code_cancels_previous(self):
        self.ask()
        first = self.last_code()
        self.ask()
        second = self.last_code()
        if first != second:
            self.assertEqual(self.verify(first).status_code, 400)
        self.assertEqual(self.verify(second).status_code, 200)

    # --- Неправильний, прострочений, вичерпаний ------------------------------------------------

    def test_wrong_code(self):
        self.ask()
        code = self.last_code()
        r = self.verify(self.wrong(code))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Залишилось спроб: 4", r.json()["code"][0])
        self.assertEqual(DriverLoginCode.objects.get(phone=PHONE).attempts, 1)
        self.assertEqual(self.verify("abc").status_code, 400)
        self.assertEqual(self.verify(code).status_code, 200)

    def test_expired_code(self):
        self.ask()
        code = self.last_code()
        DriverLoginCode.objects.update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
        r = self.verify(code)
        self.assertEqual(r.status_code, 400)
        self.assertIn("застарів", r.json()["code"][0])

    def test_attempts_exhausted(self):
        self.ask()
        code = self.last_code()
        for _ in range(4):
            self.verify(self.wrong(code))
        r = self.verify(self.wrong(code))
        self.assertIn("Забагато неправильних спроб", r.json()["code"][0])
        r = self.verify(code)  # навіть правильний код після 5 помилок не діє
        self.assertEqual(r.status_code, 400)
        self.assertIn("Забагато неправильних спроб", r.json()["code"][0])
        self.assertFalse(DriverAccess.objects.filter(driver=self.driver).exists())

    # --- Невідомий номер і хто не входить -------------------------------------------------------

    def test_unknown_number_gets_same_answer(self):
        known = self.ask()
        unknown = self.ask("+380509999999")
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.json()["detail"], unknown.json()["detail"])
        self.assertEqual(len(StubSms.outbox), 1)  # SMS лише справжньому водієві
        # Перевірка коду для невідомого номера відповідає так само, як неправильний код водія
        r = self.verify("123456", phone="+380509999999")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Залишилось спроб: 4", r.json()["code"][0])

    def test_dismissed_driver_cannot_login(self):
        self.driver.is_active = False
        self.driver.save()
        self.assertEqual(self.ask().status_code, 200)
        self.assertEqual(len(StubSms.outbox), 0)
        self.assertEqual(self.verify("123456").status_code, 400)

    def test_driver_dismissed_after_code_sent(self):
        self.ask()
        code = self.last_code()
        self.driver.is_active = False
        self.driver.save()
        self.assertEqual(self.verify(code).status_code, 400)
        self.assertFalse(DriverAccess.objects.filter(driver=self.driver).exists())

    def test_blocked_carrier_driver_cannot_login(self):
        self.carrier.blocked_at = timezone.now()
        self.carrier.save()
        self.ask()
        self.assertEqual(len(StubSms.outbox), 0)

    def test_same_phone_at_two_carriers_is_refused(self):
        other = driver(carrier(code="99990002", name="Інший"), lic="ВХК 000002", last="Петренко")
        other.phone = PHONE
        other.save()
        self.assertEqual(self.ask().status_code, 200)
        self.assertEqual(StubSms.outbox[-1], (PHONE, AMBIGUOUS_TEXT))
        self.assertEqual(self.verify("123456").status_code, 400)
        self.assertFalse(DriverAccess.objects.exists())

    # --- Обмеження частоти ----------------------------------------------------------------------

    def test_sms_limit_per_phone(self):
        for i in range(3):
            self.assertEqual(self.ask(ip=f"10.0.1.{i}").status_code, 200)
        r = self.ask(ip="10.0.1.9")
        self.assertEqual(r.status_code, 429)
        self.assertEqual(len(StubSms.outbox), 3)

    def test_sms_limit_per_ip(self):
        for i in range(10):
            self.assertEqual(self.ask(f"+38050000000{i}").status_code, 200)
        self.assertEqual(self.ask("+380500000099").status_code, 429)

    def test_wrong_codes_limit_per_ip(self):
        # 4 номери × 5 спроб = 20 неправильних кодів з однієї IP — далі пауза
        for i in range(4):
            phone = f"+38050111111{i}"
            self.ask(phone, ip=f"10.0.2.{i}")
            for _ in range(5):
                self.verify("123456", phone=phone)
        self.ask("+380501111119", ip="10.0.2.9")
        self.assertEqual(self.verify("123456", phone="+380501111119").status_code, 429)

    # --- Сесія й вихід ---------------------------------------------------------------------------

    def login(self) -> str:
        self.ask()
        return self.verify(self.last_code()).json()["path"].removeprefix("/d/")

    def test_logout(self):
        token = self.login()
        r = self.client.post(reverse("api:driver-logout", args=[token]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(reverse("api:driver-home", args=[token])).status_code, 404)

    def test_sms_session_expires_and_extends(self):
        token = self.login()
        DriverAccess.objects.update(expires_at=timezone.now() + datetime.timedelta(days=1))
        self.client.get(reverse("api:driver-home", args=[token]))  # відвідування продовжує на 30 днів
        self.assertGreater(DriverAccess.objects.get().expires_at, timezone.now() + datetime.timedelta(days=29))
        DriverAccess.objects.update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
        self.assertEqual(self.client.get(reverse("api:driver-home", args=[token])).status_code, 404)

    def test_dispatcher_link_has_no_expiry(self):
        token = DriverAccess.issue(self.driver)
        self.assertIsNone(DriverAccess.objects.get().expires_at)
        self.assertEqual(self.client.get(reverse("api:driver-home", args=[token])).status_code, 200)
        self.assertIsNone(DriverAccess.objects.get().expires_at)


@override_settings(INTEGRATION_SMS_BACKEND="stub")
class SmsNotConnectedTests(TestCase):
    """SMS відкладено (рішення 28.12.2026): із заглушкою вхід за кодом вимкнено, /driver радить посилання."""

    @classmethod
    def setUpTestData(cls):
        cls.driver = driver(carrier())
        cls.driver.phone = PHONE
        cls.driver.save()

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        StubSms.outbox.clear()

    def test_status_says_ask_dispatcher(self):
        data = self.client.get(reverse("api:driver-login-status")).json()
        self.assertFalse(data["sms"])
        self.assertIn("Viber чи Telegram", data["detail"])
        self.assertIn("диспетчер", data["detail"])

    def test_request_and_verify_refused_without_sending(self):
        r = self.client.post(reverse("api:driver-login-request"), {"phone": PHONE}, content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.assertIn("Viber чи Telegram", r.json()["detail"])
        self.assertEqual(len(StubSms.outbox), 0)
        self.assertFalse(DriverLoginCode.objects.exists())
        r = self.client.post(reverse("api:driver-login-verify"), {"phone": PHONE, "code": "123456"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.assertFalse(DriverAccess.objects.exists())

    def test_dispatcher_link_still_works(self):
        token = DriverAccess.issue(self.driver)
        self.assertEqual(self.client.get(reverse("api:driver-home", args=[token])).status_code, 200)

    def test_real_gateway_without_key_counts_as_off(self):
        with override_settings(INTEGRATION_SMS_BACKEND="turbosms", TURBOSMS_API_TOKEN="", SMS_SENDER_NAME=""):
            self.assertFalse(self.client.get(reverse("api:driver-login-status")).json()["sms"])

    @override_settings(INTEGRATION_SMS_BACKEND=REAL_SMS)
    def test_real_gateway_turns_code_login_back_on(self):
        self.assertTrue(self.client.get(reverse("api:driver-login-status")).json()["sms"])
        r = self.client.post(reverse("api:driver-login-request"), {"phone": PHONE}, content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(StubSms.outbox), 1)


class StubSmsTests(TestCase):
    def setUp(self):
        StubSms.outbox.clear()

    def test_stub_keeps_text_and_logs_only_in_debug(self):
        with self.assertNoLogs("integrations.sms", level="WARNING"):
            StubSms().send(PHONE, "Шлях: код входу 123456.")
        self.assertEqual(StubSms.outbox[-1], (PHONE, "Шлях: код входу 123456."))
        with override_settings(DEBUG=True), self.assertLogs("integrations.sms", level="WARNING") as logs:
            StubSms().send(PHONE, "Шлях: код входу 654321.")
        self.assertIn("654321", logs.output[0])
