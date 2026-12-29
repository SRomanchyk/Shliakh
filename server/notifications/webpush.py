"""Web Push без сторонніх пакетів: шифрування повідомлення (RFC 8291, aes128gcm) і підпис VAPID (RFC 8292).

Простими словами. Браузер телефона дає адресу push-сервісу (Google, Apple, Mozilla, Microsoft) і два ключі.
Сервер шифрує текст сповіщення ключем браузера (читає лише телефон, push-сервіс — ні) і підписує запит своїм
ключем VAPID (push-сервіс бачить, що пише саме наш сервер). Усе — на пакеті cryptography і стандартному urllib.

Ключі VAPID створюються самі при першому використанні й зберігаються в базі (модель VapidKey), не в .env і не
в коді. Приватний ключ нікуди не виводиться.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

logger = logging.getLogger(__name__)

RECORD_SIZE = 4096
NETWORK_TIMEOUT = 10  # секунд на запит до push-сервісу
JWT_LIFETIME = 12 * 60 * 60  # RFC 8292: не довше доби

# Куди дозволено слати push. Адресу дає браузер водія — без переліку сервер можна було б змусити
# звертатися на довільні адреси (зокрема внутрішні). Це адреси push-сервісів усіх поширених браузерів.
ALLOWED_PUSH_HOSTS = (
    "fcm.googleapis.com", "android.googleapis.com",   # Chrome, Edge на Android, Samsung Internet
    "push.services.mozilla.com",                       # Firefox
    "push.apple.com",                                  # Safari, iPhone (iOS 16.4+)
    "notify.windows.com",                              # Edge на Windows
)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(text: str) -> bytes:
    text = str(text).strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _public_bytes(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def allowed_endpoint(endpoint: str) -> bool:
    """https і хост одного з push-сервісів (або його піддомен)."""
    try:
        parts = urlsplit(str(endpoint))
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.port not in (None, 443):
        return False
    return any(host == h or host.endswith("." + h) for h in ALLOWED_PUSH_HOSTS)


# --- RFC 8291: шифрування ------------------------------------------------------------------------

def encrypt(plaintext: bytes, ua_public: bytes, auth_secret: bytes, *, salt: bytes | None = None,
            as_private: ec.EllipticCurvePrivateKey | None = None, pad_to: int = 0) -> bytes:
    """Зашифрувати повідомлення для браузера (один запис aes128gcm, RFC 8188 + RFC 8291).

    ua_public — ключ браузера p256dh (65 байт), auth_secret — секрет auth (16 байт).
    salt і as_private — лише для перевірки на прикладі з RFC; у роботі генеруються щоразу нові.
    """
    if len(ua_public) != 65 or ua_public[0] != 4:
        raise ValueError("Ключ браузера p256dh має бути точкою P-256 (65 байт).")
    if len(auth_secret) != 16:
        raise ValueError("Секрет браузера auth має бути 16 байт.")
    salt = salt if salt is not None else os.urandom(16)
    as_private = as_private or ec.generate_private_key(ec.SECP256R1())
    as_public = _public_bytes(as_private.public_key())
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    ecdh_secret = as_private.exchange(ec.ECDH(), ua_key)

    # HKDF за RFC 5869 (видобування + розширення на один блок — нам треба ≤ 32 байт)
    prk_key = _hmac(auth_secret, ecdh_secret)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]

    # Останній (єдиний) запис: дані + 0x02 + нулі доповнення
    padding = max(0, pad_to - len(plaintext))
    record = plaintext + b"\x02" + b"\x00" * padding
    if len(record) + 16 > RECORD_SIZE:
        raise ValueError("Повідомлення завелике для одного запису push.")
    ciphertext = AESGCM(cek).encrypt(nonce, record, None)
    header = salt + struct.pack("!IB", RECORD_SIZE, len(as_public)) + as_public
    return header + ciphertext


def decrypt(body: bytes, ua_private: ec.EllipticCurvePrivateKey, auth_secret: bytes) -> bytes:
    """Зворотне розшифрування (так робить браузер) — для тестів і перевірки."""
    salt, (rs, idlen) = body[:16], struct.unpack("!IB", body[16:21])
    as_public = body[21:21 + idlen]
    ciphertext = body[21 + idlen:]
    ua_public = _public_bytes(ua_private.public_key())
    as_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public)
    ecdh_secret = ua_private.exchange(ec.ECDH(), as_key)
    prk_key = _hmac(auth_secret, ecdh_secret)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    record = AESGCM(cek).decrypt(nonce, ciphertext, None).rstrip(b"\x00")
    if not record.endswith(b"\x02"):
        raise ValueError("Немає позначки останнього запису.")
    return record[:-1]


# --- RFC 8292: VAPID -------------------------------------------------------------------------------

@dataclass
class Vapid:
    private_key: ec.EllipticCurvePrivateKey
    public_key: str  # base64url, 65 байт — віддається браузеру як applicationServerKey


def vapid_keys() -> Vapid:
    """Ключі VAPID платформи. Немає — створити (один раз; паралельні запити отримають той самий запис)."""
    from .models import VapidKey

    row = VapidKey.objects.order_by("id").first()
    if row is None:
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        VapidKey.objects.create(private_pem=pem, public_key=b64url(_public_bytes(key.public_key())))
        logger.info("Створено ключі VAPID для web push (публічний ключ — у відповіді сторінці водія).")
        # Якщо два процеси створили ключі одночасно, усі беруть найстаріший — ключ один для всіх
        row = VapidKey.objects.order_by("id").first()
    private = serialization.load_pem_private_key(row.private_pem.encode(), password=None)
    return Vapid(private_key=private, public_key=row.public_key)


def vapid_subject() -> str:
    """Контакт сервера для push-сервісів (поле sub): mailto: або https-адреса. Apple вимагає справжній."""
    subject = getattr(settings, "WEB_PUSH_SUBJECT", "")
    if subject:
        return subject
    site = getattr(settings, "SITE_URL", "") or ""
    if site.startswith("https://"):
        return site
    sender = getattr(settings, "DEFAULT_FROM_EMAIL", "") or ""
    address = sender.rsplit("<", 1)[-1].rstrip(">").strip()
    return f"mailto:{address}" if "@" in address else "mailto:noreply@shliakh.example"


def vapid_jwt(endpoint: str, key: ec.EllipticCurvePrivateKey, subject: str, now: int | None = None) -> str:
    """Підписаний ES256 токен JWT для заголовка Authorization (RFC 8292, розділ 2)."""
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(now or time.time()) + JWT_LIFETIME,
              "sub": subject}
    header = {"typ": "JWT", "alg": "ES256"}
    signing_input = (b64url(json.dumps(header, separators=(",", ":")).encode()) + "."
                     + b64url(json.dumps(claims, separators=(",", ":")).encode()))
    der = key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return signing_input + "." + b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


# --- Відправка -------------------------------------------------------------------------------------

@dataclass
class PushResult:
    status: int            # код відповіді push-сервісу; 0 — мережа недоступна
    gone: bool = False     # підписки більше немає (404/410) — вимкнути

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


def send(endpoint: str, p256dh: str, auth: str, payload: dict, *, urgency: str = "normal",
         ttl: int = 24 * 60 * 60, topic: str = "", vapid: Vapid | None = None) -> PushResult:
    """Надіслати одне push-повідомлення. Мережеві збої не кидають виняток — лише результат зі status=0."""
    if not allowed_endpoint(endpoint):
        return PushResult(status=0, gone=True)
    vapid = vapid or vapid_keys()
    body = encrypt(json.dumps(payload, ensure_ascii=False).encode(), b64url_decode(p256dh), b64url_decode(auth))
    headers = {
        "Authorization": f"vapid t={vapid_jwt(endpoint, vapid.private_key, vapid_subject())}, k={vapid.public_key}",
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(ttl),
        "Urgency": urgency,
    }
    if topic:
        headers["Topic"] = topic[:32]
    request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=NETWORK_TIMEOUT) as response:  # noqa: S310 — лише https push-сервіси
            return PushResult(status=response.status)
    except urllib.error.HTTPError as e:
        return PushResult(status=e.code, gone=e.code in (404, 410))
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        logger.warning("Push-сервіс недоступний (%s): %s", urlsplit(endpoint).hostname, e.__class__.__name__)
        return PushResult(status=0)
