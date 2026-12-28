"""Захист від перебору (знахідка 5): після межі невдалих спроб — 429 з поясненням."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts import throttle
from fleet.models import DriverAccess
from fleet.tests import carrier, driver

STRONG = "Zernovoz-2027!"
User = get_user_model()


class ThrottleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("logist@throttle.example", STRONG)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def login(self, email, password, ip="127.0.0.1"):
        return self.client.post(reverse("api:login"), {"email": email, "password": password},
                                content_type="application/json", REMOTE_ADDR=ip)

    def test_five_wrong_passwords_lock_the_email(self):
        for _ in range(5):
            self.assertEqual(self.login(self.user.email, "wrong").status_code, 400)
        r = self.login(self.user.email, STRONG)  # навіть правильний пароль — після паузи
        self.assertEqual(r.status_code, 429)
        self.assertIn("Забагато невдалих спроб", r.json()["detail"])
        self.assertIn("хв", r.json()["detail"])
        self.assertTrue(int(r["Retry-After"]) > 0)
        # Пошта без огляду на регістр — той самий лічильник
        self.assertEqual(self.login(self.user.email.upper(), STRONG).status_code, 429)

    def test_lock_expires_after_window(self):
        for _ in range(5):
            self.login(self.user.email, "wrong")
        key = throttle.LOGIN_EMAIL._key(throttle.by_email(self.user.email))
        entry = cache.get(key)
        entry["until"] = 0  # вікно минуло
        cache.set(key, entry)
        self.assertEqual(self.login(self.user.email, STRONG).status_code, 200)

    def test_success_resets_email_counter(self):
        for _ in range(4):
            self.login(self.user.email, "wrong")
        self.assertEqual(self.login(self.user.email, STRONG).status_code, 200)
        self.client.logout()
        for _ in range(4):
            self.assertEqual(self.login(self.user.email, "wrong").status_code, 400)

    def test_many_emails_from_one_ip_locked(self):
        for i in range(20):
            self.assertEqual(self.login(f"nobody{i}@x.example", "x", ip="10.0.0.5").status_code, 400)
        self.assertEqual(self.login(self.user.email, STRONG, ip="10.0.0.5").status_code, 429)
        self.assertEqual(self.login(self.user.email, STRONG, ip="10.0.0.6").status_code, 200)

    def test_registration_attempts_limited(self):
        for _ in range(10):
            r = self.client.post(reverse("api:register"), {}, content_type="application/json")
            self.assertEqual(r.status_code, 400)
        r = self.client.post(reverse("api:register"), {}, content_type="application/json")
        self.assertEqual(r.status_code, 429)

    def test_invalid_invitation_links_limited(self):
        for i in range(10):
            self.assertEqual(self.client.get(reverse("api:invitation", args=[f"bad{i}"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("api:invitation", args=["bad"])).status_code, 429)
        r = self.client.post(reverse("api:invitation-accept", args=["bad"]), {}, content_type="application/json")
        self.assertEqual(r.status_code, 429)

    def test_invalid_driver_tokens_limited(self):
        for i in range(20):
            self.assertEqual(self.client.get(reverse("api:driver-home", args=[f"bad{i}"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("api:driver-home", args=["bad"])).status_code, 429)


class ValidDriverTokenTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_valid_token_not_counted(self):
        token = DriverAccess.issue(driver(carrier()), None)
        for _ in range(25):
            self.assertEqual(self.client.get(reverse("api:driver-home", args=[token])).status_code, 200)


class ClientIpTests(TestCase):
    def test_forwarded_only_from_local_proxy(self):
        rf = RequestFactory()
        # Через проксі Next.js: беремо останню адресу (її дописав проксі), а не підставлену відвідувачем
        r = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.7")
        self.assertEqual(throttle.client_ip(r), "203.0.113.7")
        # Напряму з інтернету X-Forwarded-For ігноруємо
        r = rf.get("/", REMOTE_ADDR="198.51.100.2", HTTP_X_FORWARDED_FOR="1.1.1.1")
        self.assertEqual(throttle.client_ip(r), "198.51.100.2")
        r = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="not-an-ip")
        self.assertEqual(throttle.client_ip(r), "127.0.0.1")

    def test_nginx_and_next_in_front(self):
        """Аудит безпеки: nginx → Next.js → Django на одному сервері. Next.js дописує адресу nginx (127.0.0.1),
        тож остання адреса — не відвідувач. Без пропуску своїх проксі всі люди мали б одну IP, і 20 чужих
        невдалих входів закривали б вхід усім."""
        rf = RequestFactory()
        r = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="203.0.113.7, 127.0.0.1")
        self.assertEqual(throttle.client_ip(r), "203.0.113.7")
        # Відвідувач підставив «127.0.0.1» і чужу адресу — до них черга не доходить
        r = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="127.0.0.1, 1.1.1.1, 203.0.113.7, 127.0.0.1")
        self.assertEqual(throttle.client_ip(r), "203.0.113.7")
        # Адмінка: nginx → Django напряму
        r = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="203.0.113.8")
        self.assertEqual(throttle.client_ip(r), "203.0.113.8")
        # Розробка на одному комп'ютері: усі адреси свої
        r = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="::1, 127.0.0.1")
        self.assertEqual(throttle.client_ip(r), "127.0.0.1")

    def test_trusted_proxy_networks_from_settings(self):
        rf = RequestFactory()
        with self.settings(TRUSTED_PROXIES=["127.0.0.1", "172.18.0.0/16"]):
            # Next.js в окремому контейнері (172.18.0.3) за nginx
            r = rf.get("/", REMOTE_ADDR="172.18.0.3", HTTP_X_FORWARDED_FOR="203.0.113.7, 172.18.0.2")
            self.assertEqual(throttle.client_ip(r), "203.0.113.7")
        r = rf.get("/", REMOTE_ADDR="172.18.0.3", HTTP_X_FORWARDED_FOR="203.0.113.7")
        self.assertEqual(throttle.client_ip(r), "172.18.0.3")  # без налаштування контейнеру не віримо


class AdminLoginThrottleTests(TestCase):
    """Аудит безпеки: вхід в адмінку оператора теж обмежує перебір пароля."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("operator@throttle.example", STRONG, is_staff=True)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def admin_login(self, password, ip="127.0.0.1", email=None):
        return self.client.post("/admin/login/", {"username": email or self.staff.email, "password": password},
                                REMOTE_ADDR=ip)

    def test_wrong_passwords_lock_admin_login(self):
        for _ in range(5):
            self.assertEqual(self.admin_login("wrong").status_code, 200)  # форма з помилкою
        r = self.admin_login(STRONG)
        self.assertEqual(r.status_code, 429)
        self.assertTrue(int(r["Retry-After"]) > 0)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_success_logs_in_and_resets_counter(self):
        for _ in range(4):
            self.admin_login("wrong")
        r = self.admin_login(STRONG)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get("/admin/").status_code, 200)
        self.assertEqual(cache.get(throttle.LOGIN_EMAIL._key(throttle.by_email(self.staff.email))), None)

    def test_cabinet_and_admin_share_counters(self):
        for _ in range(5):
            self.client.post(reverse("api:login"), {"email": self.staff.email, "password": "wrong"},
                             content_type="application/json")
        self.assertEqual(self.admin_login(STRONG).status_code, 429)

    def test_login_page_still_opens(self):
        self.assertEqual(self.client.get("/admin/login/").status_code, 200)
