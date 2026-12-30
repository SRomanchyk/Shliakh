"""Відправник подій для зовнішніх систем (вебхуків) з черги ``WebhookDelivery``.

За замовчуванням **вимкнено**: ``INTEGRATION_WEBHOOKS_ENABLED=False`` — події накопичуються в черзі зі
станом «очікує», але нікуди не відправляються. Увімкнути — у ``.env`` сервера, коли перша компанія
справді підключатиме свою систему.

Захист (ніхто не повинен змусити наш сервер звертатися всередину нашої мережі — SSRF):
* лише ``https://`` і стандартні порти 443 чи 8443;
* адреса розв'язується в IP один раз; якщо хоч одна адреса не публічна (локальна, приватна, службова) —
  відмова; з'єднання йде саме на перевірену IP (без повторного DNS-запиту), ім'я — для TLS (SNI);
* перенаправлення (3xx) не виконуються; тайм-аут 5 с; тіло події до 64 КБ, відповідь читаємо до 2 КБ.

Підпис: ``X-Shliakh-Signature: sha256=<hex>``, де hex = HMAC-SHA256(секрет, «<timestamp>.<тіло>»);
timestamp — у ``X-Shliakh-Timestamp`` (секунди Unix). Отримувач перевіряє підпис і свіжість часу.

Повтори: 1 хв, 5 хв, 30 хв, 2 год, 6 год, 24 год; після цього — «не доставлено».
"""

import hashlib
import hmac
import http.client
import ipaddress
import json
import socket
import ssl
import time
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import WebhookDelivery

TIMEOUT = 5
MAX_BODY = 64 * 1024
MAX_RESPONSE = 2048
ALLOWED_PORTS = {443, 8443}
RETRY_DELAYS = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2),
                timedelta(hours=6), timedelta(hours=24)]
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
USER_AGENT = "Shliakh-Webhooks/1"


class UnsafeUrl(ValueError):
    """Адреса не годиться для відправки (не https, приватна мережа тощо). Текст — для людини."""


def enabled() -> bool:
    return bool(getattr(settings, "INTEGRATION_WEBHOOKS_ENABLED", False))


def _public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def check_url(url: str, resolve: bool = True) -> tuple[str, int, str, str | None]:
    """Перевірити адресу підписки. Повертає (ім'я хоста, порт, шлях із запитом, перевірена IP).

    resolve=False — лише перевірка формату (при збереженні підписки в кабінеті); IP перевіряється
    при кожній відправці, бо DNS може змінитися.
    """
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port or 443
    except ValueError as e:
        raise UnsafeUrl("Неправильна адреса.") from e
    if parts.scheme != "https":
        raise UnsafeUrl("Адреса має починатися з https:// — інакше дані йдуть мережею відкрито.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeUrl("В адресі немає імені сервера.")
    if parts.username or parts.password:
        raise UnsafeUrl("Логін і пароль в адресі не підтримуються: перевірка — підписом.")
    if port not in ALLOWED_PORTS:
        raise UnsafeUrl("Дозволені лише порти 443 і 8443.")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")):
        raise UnsafeUrl("Внутрішні адреси заборонені.")
    try:  # адреса — сама IP
        if not _public(host.strip("[]")):
            raise UnsafeUrl("Адреса веде в приватну чи службову мережу — так не можна.")
    except ValueError as e:
        if isinstance(e, UnsafeUrl):
            raise
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    if not resolve:
        return host, port, path, None
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise UnsafeUrl("Не вдалося знайти сервер за цією адресою (DNS).") from e
    ips = sorted({info[4][0] for info in infos})
    if not ips or not all(_public(ip) for ip in ips):
        raise UnsafeUrl("Адреса веде в приватну чи службову мережу — так не можна.")
    return host, port, path, ips[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS на заздалегідь перевірену IP; сертифікат перевіряється за іменем хоста."""

    def __init__(self, host, ip, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _http_post(host: str, ip: str, port: int, path: str, body: bytes, headers: dict) -> tuple[int, str]:
    """Один POST без перенаправлень. Повертає (код відповіді, початок тексту відповіді)."""
    conn = _PinnedHTTPSConnection(host, ip, port, TIMEOUT)
    try:
        conn.request("POST", path, body=body, headers=headers)
        resp = conn.getresponse()
        text = resp.read(MAX_RESPONSE).decode("utf-8", "replace")
        return resp.status, text
    finally:
        conn.close()


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def body_of(delivery: WebhookDelivery) -> bytes:
    payload = {"id": str(delivery.event_id), **delivery.payload}
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def _fail(delivery: WebhookDelivery, error: str, status: int | None, now) -> None:
    delivery.attempts += 1
    delivery.last_error, delivery.last_status = error[:500], status
    if delivery.attempts >= MAX_ATTEMPTS:
        delivery.state = WebhookDelivery.State.FAILED
    else:
        delivery.next_attempt_at = now + RETRY_DELAYS[delivery.attempts - 1]


def deliver(delivery: WebhookDelivery, now=None) -> bool:
    """Спробувати відправити одне відправлення. Стан і спроби зберігаються. True — доставлено."""
    now = now or timezone.now()
    sub = delivery.subscription
    status = None
    try:
        if not sub.is_active:
            raise UnsafeUrl("Підписку вимкнено.")
        body = body_of(delivery)
        if len(body) > MAX_BODY:
            raise UnsafeUrl("Дані події завеликі.")
        host, port, path, ip = check_url(sub.url)
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
            "X-Shliakh-Event": delivery.event,
            "X-Shliakh-Delivery": str(delivery.event_id),
            "X-Shliakh-Timestamp": timestamp,
            "X-Shliakh-Signature": sign(sub.secret(), timestamp, body),
        }
        status, text = _http_post(host, ip, port, path, body, headers)
        if not 200 <= status < 300:
            raise UnsafeUrl(f"Відповідь {status}: {text[:200]}")
    except UnsafeUrl as e:
        _fail(delivery, str(e), status, now)
    except (OSError, http.client.HTTPException, ssl.SSLError) as e:
        _fail(delivery, f"Помилка з'єднання: {e.__class__.__name__}: {e}", status, now)
    except Exception as e:  # noqa: BLE001 — напр. секрет не розшифрувався після зміни SECRET_KEY
        _fail(delivery, f"Помилка: {e.__class__.__name__}", status, now)
    else:
        delivery.state, delivery.sent_at = WebhookDelivery.State.SENT, now
        delivery.attempts += 1
        delivery.last_status, delivery.last_error = status, ""
    delivery.save(update_fields=["state", "attempts", "next_attempt_at", "last_status", "last_error", "sent_at"])
    return delivery.state == WebhookDelivery.State.SENT


def send_due(limit: int = 100, now=None) -> dict:
    """Відправити те, чому настав час. Якщо відправку вимкнено на платформі — нічого не робить."""
    due = WebhookDelivery.objects.filter(state=WebhookDelivery.State.PENDING,
                                         next_attempt_at__lte=now or timezone.now())
    if not enabled():
        return {"enabled": False, "pending": due.count(), "sent": 0, "failed": 0}
    sent = failed = 0
    ids = list(due.order_by("next_attempt_at", "id").values_list("id", flat=True)[:limit])
    for pk in ids:
        with transaction.atomic():
            delivery = (WebhookDelivery.objects.select_for_update(skip_locked=True)
                        .select_related("subscription").filter(pk=pk, state=WebhookDelivery.State.PENDING).first())
            if delivery is None:  # забрав паралельний відправник
                continue
            if deliver(delivery, now=now):
                sent += 1
            else:
                failed += 1
    return {"enabled": True, "pending": len(ids), "sent": sent, "failed": failed}
