"""Push водію (рішення 29.12.2026): шифрування RFC 8291, підпис VAPID RFC 8292, відправка з підміненим HTTP,
сповіщення на сторінці водія, підписки й тригери рейсу. Жодних справжніх запитів до push-сервісів."""

import io
import json
import urllib.error
from unittest import mock

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from companies.models import Membership
from fleet.models import DriverAccess, Tractor
from trips import change_services as changes
from trips.models import Trip

from . import driver as driver_push
from . import webpush
from .models import DriverNotice, DriverPushSubscription, VapidKey

D = webpush.b64url_decode

# RFC 8291, Appendix A
RFC = {
    "plaintext": "V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24",
    "as_private": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
    "as_public": "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8",
    "ua_private": "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94",
    "ua_public": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    "salt": "DGv6ra1nlYgDCS1FRnbzlw",
    "body": ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
             "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
             "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"),
}
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc123"


def _private(b64: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(D(b64), "big"), ec.SECP256R1())


def browser_keys():
    """Ключі «браузера» для тестів: приватний і пара (p256dh, auth) у base64url."""
    key = ec.generate_private_key(ec.SECP256R1())
    return key, webpush.b64url(webpush._public_bytes(key.public_key())), webpush.b64url(b"0123456789abcdef")


class EncryptionTests(SimpleTestCase):
    def test_rfc8291_appendix_a(self):
        body = webpush.encrypt(D(RFC["plaintext"]), D(RFC["ua_public"]), D(RFC["auth"]), salt=D(RFC["salt"]),
                               as_private=_private(RFC["as_private"]))
        self.assertEqual(webpush.b64url(body), RFC["body"])
        # заголовок: salt, rs = 4096, довжина ключа 65, публічний ключ сервера
        self.assertEqual(webpush.b64url(body[21:86]), RFC["as_public"])
        self.assertEqual(body[16:21], b"\x00\x00\x10\x00\x41")

    def test_rfc8291_decrypt_reference(self):
        plain = webpush.decrypt(D(RFC["body"]), _private(RFC["ua_private"]), D(RFC["auth"]))
        self.assertEqual(plain, b"When I grow up, I want to be a watermelon")

    def test_roundtrip_with_padding_and_fresh_keys(self):
        key, p256dh, auth = browser_keys()
        message = json.dumps({"body": "Заїжджайте на ворота 3"}, ensure_ascii=False).encode()
        a = webpush.encrypt(message, D(p256dh), D(auth), pad_to=200)
        b = webpush.encrypt(message, D(p256dh), D(auth))
        self.assertNotEqual(a[:16], b[:16])  # щоразу нова сіль
        self.assertEqual(webpush.decrypt(a, key, D(auth)), message)
        self.assertEqual(webpush.decrypt(b, key, D(auth)), message)

    def test_bad_keys_rejected(self):
        with self.assertRaises(ValueError):
            webpush.encrypt(b"x", b"\x04" + b"\x00" * 10, b"0" * 16)
        with self.assertRaises(ValueError):
            webpush.encrypt(b"x", D(RFC["ua_public"]), b"short")

    def test_allowed_endpoints(self):
        for ok in (ENDPOINT, "https://updates.push.services.mozilla.com/wpush/v2/x", "https://web.push.apple.com/Q",
                   "https://wns2-db5p.notify.windows.com/w/?token=1"):
            self.assertTrue(webpush.allowed_endpoint(ok), ok)
        for bad in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://evil.com/fcm.googleapis.com",
                    "https://fcm.googleapis.com.evil.com/x", "https://fcm.googleapis.com:8443/x", "", "javascript:x"):
            self.assertFalse(webpush.allowed_endpoint(bad), bad)


class VapidTests(TestCase):
    def test_keys_created_once_and_jwt_verifies(self):
        self.assertFalse(VapidKey.objects.exists())
        v1 = webpush.vapid_keys()
        v2 = webpush.vapid_keys()
        self.assertEqual(VapidKey.objects.count(), 1)
        self.assertEqual(v1.public_key, v2.public_key)
        self.assertEqual(len(D(v1.public_key)), 65)

        token = webpush.vapid_jwt(ENDPOINT + "?x=1", v1.private_key, "mailto:ops@shliakh.example", now=1_000_000)
        head, claims, sig = token.split(".")
        self.assertEqual(json.loads(D(head)), {"typ": "JWT", "alg": "ES256"})
        self.assertEqual(json.loads(D(claims)), {"aud": "https://fcm.googleapis.com", "exp": 1_000_000 + 43200,
                                                 "sub": "mailto:ops@shliakh.example"})
        raw = D(sig)
        self.assertEqual(len(raw), 64)
        der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), D(v1.public_key))
        public.verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))  # не кидає — підпис вірний
        with self.assertRaises(InvalidSignature):
            public.verify(der, f"{head}.{claims}x".encode(), ec.ECDSA(hashes.SHA256()))

    def test_subject(self):
        with self.settings(WEB_PUSH_SUBJECT="", SITE_URL="https://shliakh.ua", DEFAULT_FROM_EMAIL="a@b.ua"):
            self.assertEqual(webpush.vapid_subject(), "https://shliakh.ua")
        with self.settings(WEB_PUSH_SUBJECT="", SITE_URL="http://localhost:3000",
                           DEFAULT_FROM_EMAIL="Шлях <noreply@shliakh.ua>"):
            self.assertEqual(webpush.vapid_subject(), "mailto:noreply@shliakh.ua")


class FakeResponse:
    def __init__(self, status=201):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PushBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.get(allocation__order__number=1042, seq=10)  # Зерно-Логістик, заплановано
        cls.driver = cls.trip.driver
        cls.zl = Membership.objects.get(user__email="dispatch@zernolog.example")

    def setUp(self):
        self.token = DriverAccess.issue(self.driver)
        self.access = DriverAccess.objects.get(driver=self.driver)
        self.key, self.p256dh, self.auth = browser_keys()

    def url(self, name, *args):
        return reverse(f"api:{name}", args=[self.token, *args])

    def subscribe(self, endpoint=ENDPOINT, **extra):
        return self.client.post(self.url("driver-push-subscribe"),
                                {"endpoint": endpoint, "keys": {"p256dh": self.p256dh, "auth": self.auth}, **extra},
                                content_type="application/json")


@mock.patch("notifications.webpush.urllib.request.urlopen")
class SendTests(PushBase):
    def test_notify_saves_and_pushes_encrypted(self, urlopen):
        urlopen.return_value = FakeResponse(201)
        self.assertEqual(self.subscribe().status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            driver_push.notify_driver(self.trip, "queue_call", "Заїжджайте: ворота 2", url="/d/queue", sound=True)
        notice = DriverNotice.objects.get(kind="queue_call")
        self.assertEqual((notice.driver, notice.trip, notice.sound, notice.url, notice.pushed),
                         (self.driver, self.trip, True, "/d/queue", 1))
        request = urlopen.call_args.args[0]
        self.assertEqual(urlopen.call_args.kwargs["timeout"], webpush.NETWORK_TIMEOUT)
        self.assertEqual(request.full_url, ENDPOINT)
        self.assertEqual(request.get_header("Content-encoding"), "aes128gcm")
        self.assertEqual(request.get_header("Urgency"), "high")
        auth = request.get_header("Authorization")
        self.assertTrue(auth.startswith("vapid t="))
        self.assertIn(f"k={VapidKey.objects.get().public_key}", auth)
        payload = json.loads(webpush.decrypt(request.data, self.key, D(self.auth)))
        self.assertEqual((payload["body"], payload["url"], payload["sound"]), ("Заїжджайте: ворота 2", "/d/queue", True))
        sub = DriverPushSubscription.objects.get()
        self.assertIsNotNone(sub.last_success_at)

    def test_without_link_only_saved(self, urlopen):
        self.subscribe()
        DriverAccess.objects.filter(driver=self.driver).update(is_active=False)
        with self.captureOnCommitCallbacks(execute=True):
            driver_push.notify_driver(self.trip, "x", "Текст")
        self.assertTrue(DriverNotice.objects.filter(kind="x").exists())
        urlopen.assert_not_called()

    def test_no_driver_nothing(self, urlopen):
        driver_push.notify_driver(None, "x", "Текст")
        self.assertFalse(DriverNotice.objects.exists())

    def test_foreign_url_dropped(self, urlopen):
        driver_push.notify_driver(self.trip, "x", "Текст", url="https://evil.example/")
        driver_push.notify_driver(self.trip, "y", "Текст", url="/d//evil.example")
        self.assertEqual(set(DriverNotice.objects.values_list("url", flat=True)), {""})

    def test_gone_subscription_disabled(self, urlopen):
        urlopen.side_effect = urllib.error.HTTPError(ENDPOINT, 410, "Gone", {}, None)
        self.subscribe()
        with self.captureOnCommitCallbacks(execute=True):
            driver_push.notify_driver(self.trip, "x", "Текст")
        sub = DriverPushSubscription.objects.get()
        self.assertFalse(sub.is_active)
        self.assertIn("410", sub.disabled_reason)

    def test_network_error_does_not_break(self, urlopen):
        urlopen.side_effect = urllib.error.URLError("timed out")
        self.subscribe()
        with self.captureOnCommitCallbacks(execute=True):
            driver_push.notify_driver(self.trip, "x", "Текст")
        sub = DriverPushSubscription.objects.get()
        self.assertTrue(sub.is_active)
        self.assertEqual(sub.failures, 1)
        self.assertEqual(DriverNotice.objects.get().pushed, 0)

    def test_new_login_disables_old_phone(self, urlopen):
        urlopen.return_value = FakeResponse(201)
        self.subscribe()
        self.client.get(self.url("driver-home"))  # звичайний вхід (touch) підписку не чіпає
        self.assertTrue(DriverPushSubscription.objects.get().is_active)
        DriverAccess.issue(self.driver)  # вхід на новому телефоні
        sub = DriverPushSubscription.objects.get()
        self.assertFalse(sub.is_active)
        with self.captureOnCommitCallbacks(execute=True):
            driver_push.notify_driver(self.trip, "x", "Текст")
        urlopen.assert_not_called()


@mock.patch("notifications.webpush.urllib.request.urlopen", return_value=FakeResponse(201))
class DriverPageTests(PushBase):
    def test_notices_list_and_read(self, urlopen):
        driver_push.notify_driver(self.trip, "a", "Перше")
        driver_push.notify_driver(self.trip, "b", "Друге", sound=True)
        r = self.client.get(self.url("driver-notices"))
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual([n["text"] for n in data["unread"]], ["Друге", "Перше"])
        self.assertEqual(len(D(data["push_key"])), 65)
        self.assertEqual(data["push_devices"], 0)
        first = data["unread"][1]["id"]
        r = self.client.post(self.url("driver-notices-read"), {"ids": [first]}, content_type="application/json")
        self.assertEqual(r.json()["read"], 1)
        data = self.client.get(self.url("driver-notices")).json()
        self.assertEqual([n["text"] for n in data["unread"]], ["Друге"])
        self.assertEqual([n["text"] for n in data["recent"]], ["Перше"])
        self.client.post(self.url("driver-notices-read"), {}, content_type="application/json")
        self.assertFalse(DriverNotice.objects.filter(read_at__isnull=True).exists())

    def test_other_driver_notices_hidden(self, urlopen):
        other = Trip.objects.exclude(driver=self.driver).exclude(driver__isnull=True).first()
        driver_push.notify_driver(other, "a", "Чуже")
        self.assertEqual(self.client.get(self.url("driver-notices")).json()["unread"], [])

    def test_subscribe_validation(self, urlopen):
        self.assertEqual(self.subscribe("https://127.0.0.1/x").status_code, 400)
        self.p256dh = "abc"
        self.assertEqual(self.subscribe().status_code, 400)
        self.assertFalse(DriverPushSubscription.objects.exists())

    def test_subscribe_unsubscribe(self, urlopen):
        self.subscribe()
        self.subscribe()  # повторно — той самий запис
        self.assertEqual(DriverPushSubscription.objects.count(), 1)
        self.assertEqual(self.client.get(self.url("driver-notices")).json()["push_devices"], 1)
        r = self.client.post(self.url("driver-push-unsubscribe"), {"endpoint": ENDPOINT},
                             content_type="application/json")
        self.assertEqual(r.json()["disabled"], 1)

    def test_bad_token_404(self, urlopen):
        r = self.client.get(reverse("api:driver-notices", args=["nope"]))
        self.assertEqual(r.status_code, 404)


@mock.patch("notifications.webpush.urllib.request.urlopen", return_value=FakeResponse(201))
class TriggerTests(PushBase):
    def kinds(self, driver=None):
        return list(DriverNotice.objects.filter(driver=driver or self.driver).values_list("kind", flat=True))

    def test_trip_assigned(self, urlopen):
        self.client.force_login(self.zl.user)
        trip = self.trip
        allocation = trip.allocation
        allocation.trips += 1  # вільне місце для ще одного рейсу за договором
        allocation.save(update_fields=["trips"])
        r = self.client.post(reverse("api:trip-create"), {"allocation": trip.allocation_id, "tractor": trip.tractor_id,
                                                          "date": str(trip.date)}, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertIn("trip_assigned", self.kinds())

    def test_carrier_cancel(self, urlopen):
        self.client.force_login(self.zl.user)
        r = self.client.post(reverse("api:trip-cancel", args=[self.trip.id]), {}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        notice = DriverNotice.objects.get(driver=self.driver, kind="trip_cancelled")
        self.assertTrue(notice.sound)

    def test_customer_cancel_applied(self, urlopen):
        req = changes.request_cancel(self.trip, self.trip.order.customer, "Покупець переніс приймання")
        if req.applied_at is None:
            changes.approve(req, user=self.zl.user)
        self.assertIn("trip_cancelled", self.kinds())

    def test_crew_change_notifies_both_drivers(self, urlopen):
        old = self.driver
        tractor = Tractor.objects.get(plate="AE7120KT")  # інший водій (Савчук)
        changes.request_crew_change(self.trip, self.trip.allocation.carrier, "Тягач не завівся", tractor,
                                    user=self.zl.user)
        self.trip.refresh_from_db()
        self.assertNotEqual(self.trip.driver, old)
        self.assertIn("trip_removed", self.kinds(old))
        self.assertIn("crew_changed", self.kinds(self.trip.driver))
