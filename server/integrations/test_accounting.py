"""Фундамент зв'язку з обліковими системами: ключі API, /api/v1/, зовнішні коди, події й відправник.

Демо-дані (load_demo_tracking): замовник Агро-Схід; замовлення 1042 — перевізники Південьтранс-Агро
й Зерно-Логістик. У кожній демо-компанії один працівник — адміністратор.
"""

import hashlib
import hmac
import io
import json
import socket
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from billing.models import Invoice
from companies.models import Company, Membership
from orders.models import Order
from trips import services as trip_services
from trips.models import Trip

from . import accounting, outbox, webhooks
from .base import NotConnected
from .models import ApiKey, ExternalRef, WebhookDelivery, WebhookSubscription

AGRO = "logist@agro-shid.example"
PT = "dispatch@pivdentrans.example"
ZL = "dispatch@zernolog.example"
PUBLIC_IP = "93.184.215.14"


def addrinfo(ip):
    return lambda host, port, *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=io.StringIO())
        cls.o1042 = Order.objects.get(number=1042)
        cls.agro = cls.o1042.customer
        cls.pt = Company.objects.get(code="99000108")
        cls.zl = Company.objects.get(code="99000109")

    def user(self, email):
        return get_user_model().objects.get(email=email)

    def key_for(self, company, name="BAS"):
        return ApiKey.issue(company, name)[1]

    def v1(self, name, key, **params):
        return self.client.get(reverse(f"v1:{name}"), params, HTTP_AUTHORIZATION=f"Api-Key {key}")

    def pull_all(self, name, key, **params):
        """Забрати весь список сторінками за курсором next."""
        items, cursor = [], {}
        for _ in range(500):
            r = self.v1(name, key, **params, **cursor)
            self.assertEqual(r.status_code, 200, r.content)
            data = r.json()
            items += data["results"]
            if not data["has_more"]:
                return items
            cursor = data["next"]
        self.fail("курсор не закінчився")


class ApiKeyTests(Base):
    def test_key_stored_as_hash_only(self):
        key, raw = ApiKey.issue(self.agro, "BAS")
        self.assertTrue(raw.startswith("shl_"))
        self.assertEqual(key.key_hash, hashlib.sha256(raw.encode()).hexdigest())
        self.assertNotIn(raw, key.key_hash)
        self.assertTrue(raw.startswith(key.key_prefix))
        self.assertEqual(ApiKey.find(raw), key)
        self.assertIsNone(ApiKey.find(raw + "x"))

    def test_index_and_last_used(self):
        key, raw = ApiKey.issue(self.agro, "BAS")
        r = self.v1("index", raw)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["company"]["id"], self.agro.id)
        key.refresh_from_db()
        self.assertIsNotNone(key.last_used_at)

    def test_without_key_or_with_session_denied(self):
        self.assertIn(self.client.get(reverse("v1:trips")).status_code, (401, 403))
        self.client.force_login(self.user(AGRO))  # вхід кабінету ключа не замінює
        self.assertIn(self.client.get(reverse("v1:trips")).status_code, (401, 403))
        r = self.client.get(reverse("v1:trips"), HTTP_AUTHORIZATION="Api-Key shl_wrong")
        self.assertEqual(r.status_code, 401)

    def test_revoked_key_does_not_work(self):
        key, raw = ApiKey.issue(self.agro, "BAS")
        self.assertEqual(self.v1("index", raw).status_code, 200)
        key.revoked_at = timezone.now()
        key.save()
        self.assertEqual(self.v1("index", raw).status_code, 401)

    def test_only_get(self):
        raw = self.key_for(self.agro)
        for method in ("post", "put", "patch", "delete"):
            r = getattr(self.client, method)(reverse("v1:orders"), {}, content_type="application/json",
                                             HTTP_AUTHORIZATION=f"Api-Key {raw}")
            self.assertIn(r.status_code, (403, 405), method)

    def test_trips_isolated_by_company(self):
        zl_trips = {t["id"] for t in self.pull_all("trips", self.key_for(self.zl))}
        expected = set(Trip.objects.filter(allocation__carrier=self.zl).values_list("id", flat=True))
        self.assertEqual(zl_trips, expected)
        pt_ids = set(Trip.objects.filter(allocation__carrier=self.pt).values_list("id", flat=True))
        self.assertTrue(pt_ids)
        self.assertFalse(zl_trips & pt_ids)  # чужих рейсів конкурента не видно
        agro_trips = {t["id"] for t in self.pull_all("trips", self.key_for(self.agro))}
        self.assertTrue(pt_ids <= agro_trips)  # замовник бачить рейси всіх своїх перевізників

    def test_trip_has_weights_and_own_freight(self):
        trips = self.pull_all("trips", self.key_for(self.agro))
        loaded = [t for t in trips if t["loaded_t"] is not None]
        self.assertTrue(loaded)
        t = loaded[0]
        self.assertIsInstance(t["loaded_t"], str)  # вага рядком — без втрати точності
        self.assertIsNotNone(t["freight"])  # замовник бачить ставку
        self.assertIn("changed_at", t)
        for t in self.pull_all("trips", self.key_for(self.zl)):  # перевізник — лише свою ставку
            self.assertEqual(t["carrier"]["id"], self.zl.id)
            self.assertIsNotNone(t["freight"])

    def test_invoices_only_issuer_or_payer(self):
        # рахунки на фрахт за рейс більше не виставляються (рахунок і акт — billing/freight_bills.py); старі лишаються
        from billing.legacy_testing import issue_legacy_freight_invoice

        for trip in Trip.objects.filter(status=Trip.Status.DELIVERED, allocation__own_fleet=False):
            issue_legacy_freight_invoice(trip)
        self.assertTrue(Invoice.objects.filter(issuer=self.pt).exists(), "у демо-даних мають бути рахунки")
        zl = self.pull_all("invoices", self.key_for(self.zl))
        ids = {i["id"] for i in zl}
        self.assertFalse(ids & set(Invoice.objects.filter(issuer=self.pt).values_list("id", flat=True)))
        self.assertEqual(ids, set(Invoice.objects.filter(issuer=self.zl).values_list("id", flat=True)))
        agro = {i["id"] for i in self.pull_all("invoices", self.key_for(self.agro))}
        self.assertEqual(agro, set(Invoice.objects.filter(payer=self.agro).values_list("id", flat=True)))

    def test_acts_and_counterparties(self):
        acts = self.pull_all("acts", self.key_for(self.zl))
        expected = set(Trip.objects.filter(allocation__carrier=self.zl, signed_consignee_at__isnull=False)
                       .values_list("id", flat=True))
        self.assertEqual({a["id"] for a in acts}, expected)
        cps = {c["id"]: c for c in self.pull_all("counterparties", self.key_for(self.zl))}
        self.assertIn(self.agro.id, cps)
        self.assertNotIn(self.pt.id, cps)  # інший перевізник — конкурент, не контрагент
        self.assertNotIn("iban", cps[self.agro.id])

    def test_updated_since_cursor(self):
        raw = self.key_for(self.agro)
        everything = self.pull_all("orders", raw)
        paged = self.pull_all("orders", raw, limit=1)
        self.assertEqual([o["id"] for o in paged], [o["id"] for o in everything])  # без пропусків і повторів
        last = everything[-1]["changed_at"]
        self.assertEqual(self.pull_all("orders", raw, updated_since=last), [])
        Order.objects.filter(pk=self.o1042.pk).update(updated_at=timezone.now() + timedelta(seconds=5))
        changed = self.pull_all("orders", raw, updated_since=last)
        self.assertEqual([o["id"] for o in changed], [self.o1042.id])
        self.assertEqual(self.v1("orders", raw, updated_since="вчора").status_code, 400)

    def test_trips_changed_by_events(self):
        raw = self.key_for(self.agro)
        everything = self.pull_all("trips", raw)
        self.assertEqual([t["id"] for t in self.pull_all("trips", raw, limit=3)], [t["id"] for t in everything])
        last = everything[-1]["changed_at"]
        self.assertEqual(self.pull_all("trips", raw, updated_since=last), [])
        trip = Trip.objects.get(pk=everything[0]["id"])
        trip.events.create(kind="note", at=timezone.now(), note="тест",
                           received_at=timezone.now() + timedelta(seconds=5))
        self.assertEqual([t["id"] for t in self.pull_all("trips", raw, updated_since=last)], [trip.id])

    def test_external_refs_in_results(self):
        trip = Trip.objects.filter(allocation__carrier=self.zl).first()
        ExternalRef.objects.create(company=self.zl, system="bas", object_type="trip", object_id=trip.id,
                                   external_code="ТТН-000123")
        ExternalRef.objects.create(company=self.agro, system="bas", object_type="trip", object_id=trip.id,
                                   external_code="AGRO-1")
        zl = {t["id"]: t for t in self.pull_all("trips", self.key_for(self.zl))}
        self.assertEqual(zl[trip.id]["external_refs"], {"bas": "ТТН-000123"})  # лише свій код
        refs = self.pull_all("external-refs", self.key_for(self.zl))
        self.assertEqual([r["external_code"] for r in refs], ["ТТН-000123"])


class CabinetTests(Base):
    def login(self, email):
        self.client.force_login(self.user(email))

    def test_admin_creates_key_shown_once_and_revokes(self):
        self.login(AGRO)
        r = self.client.post(reverse("integrations:key-create"), {"name": "BAS Бухгалтерія"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        raw = r.json()["secret"]
        key = ApiKey.objects.get(pk=r.json()["key"]["id"])
        self.assertEqual(key.company, self.agro)
        overview = self.client.get(reverse("integrations:overview"))
        self.assertEqual(overview.status_code, 200)
        self.assertNotIn(raw, overview.content.decode())  # ключ більше ніде не показується
        self.assertTrue(AuditEntry.objects.filter(action="api_key_created", company=self.agro).exists())
        self.assertEqual(self.v1("index", raw).status_code, 200)
        r = self.client.post(reverse("integrations:key-revoke", args=[key.id]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["is_active"])
        self.assertTrue(AuditEntry.objects.filter(action="api_key_revoked", company=self.agro).exists())
        self.assertEqual(self.v1("index", raw).status_code, 401)

    def test_other_company_key_is_invisible(self):
        key, _ = ApiKey.issue(self.zl, "ZL")
        self.login(AGRO)
        self.assertEqual(self.client.post(reverse("integrations:key-revoke", args=[key.id])).status_code, 404)
        self.assertNotIn(key.id, [k["id"] for k in self.client.get(reverse("integrations:overview")).json()["keys"]])

    def test_non_admin_denied(self):
        user = get_user_model().objects.create(email="dispatch2@agro-shid.example")
        Membership.objects.create(user=user, company=self.agro, position=Membership.Position.DISPATCHER)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("integrations:overview")).status_code, 403)
        r = self.client.post(reverse("integrations:key-create"), {"name": "BAS"}, content_type="application/json")
        self.assertEqual(r.status_code, 403)

    def test_webhook_url_rules_and_secret(self):
        self.login(AGRO)
        url = reverse("integrations:webhook-create")
        for bad in ("http://example.com/hook", "https://localhost/hook", "https://10.1.2.3/hook",
                    "https://169.254.169.254/latest", "https://example.com:22/x", "https://user:pw@example.com/"):
            r = self.client.post(url, {"url": bad, "events": ["trip.status_changed"]}, content_type="application/json")
            self.assertEqual(r.status_code, 400, bad)
        r = self.client.post(url, {"url": "https://erp.example.com/hook", "events": ["bogus"]},
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(url, {"url": "https://erp.example.com/hook", "events": ["trip.status_changed"]},
                             content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        sub = WebhookSubscription.objects.get(pk=r.json()["webhook"]["id"])
        self.assertEqual(sub.secret(), r.json()["secret"])
        self.assertNotIn(r.json()["secret"], sub.secret_encrypted)
        self.assertTrue(AuditEntry.objects.filter(action="webhook_created", company=self.agro).exists())
        r = self.client.patch(reverse("integrations:webhook", args=[sub.id]), {"is_active": False},
                              content_type="application/json")
        self.assertFalse(r.json()["is_active"])
        self.assertTrue(AuditEntry.objects.filter(action="webhook_changed").exists())
        self.assertFalse(self.client.get(reverse("integrations:overview")).json()["webhooks_enabled"])

    def test_external_refs_only_own_records(self):
        pt_trip = Trip.objects.filter(allocation__carrier=self.pt).first()
        zl_trip = Trip.objects.filter(allocation__carrier=self.zl).first()
        url = reverse("integrations:external-refs")
        self.login(ZL)
        r = self.client.post(url, {"system": "bas", "object_type": "trip", "object_id": pt_trip.id,
                                   "external_code": "X1"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # чужий рейс — «немає такого запису»
        r = self.client.post(url, {"system": "bas", "object_type": "trip", "object_id": zl_trip.id,
                                   "external_code": "X1"}, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        r = self.client.post(url, {"system": "bas", "object_type": "trip", "object_id": zl_trip.id,
                                   "external_code": "X2"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # у запису вже є код у цій системі
        ref_id = ExternalRef.objects.get(company=self.zl).id
        self.login(PT)
        self.assertEqual(self.client.get(url).json()["refs"], [])
        self.assertEqual(self.client.delete(reverse("integrations:external-ref", args=[ref_id])).status_code, 404)
        self.login(ZL)
        self.assertEqual(self.client.delete(reverse("integrations:external-ref", args=[ref_id])).status_code, 204)


class OutboxTests(Base):
    def subscribe(self, company, events):
        sub = WebhookSubscription(company=company, url="https://erp.example.com/hook", events=events)
        sub.set_new_secret()
        sub.save()
        return sub

    def test_emit_writes_only_for_subscribers(self):
        sub = self.subscribe(self.agro, ["order.published"])
        self.subscribe(self.zl, ["trip.status_changed"])
        with self.captureOnCommitCallbacks(execute=True):
            outbox.emit([self.agro, self.zl], "order.published", {"order": {"id": 1}})
        deliveries = list(WebhookDelivery.objects.all())
        self.assertEqual(len(deliveries), 1)
        d = deliveries[0]
        self.assertEqual((d.subscription, d.event, d.state), (sub, "order.published", "pending"))
        self.assertEqual(d.payload["data"], {"order": {"id": 1}})
        with self.assertRaises(ValueError):
            outbox.emit(self.agro, "no.such.event", {})

    def test_nothing_written_without_commit(self):
        self.subscribe(self.agro, ["order.published"])
        with self.captureOnCommitCallbacks(execute=False):
            outbox.emit(self.agro, "order.published", {})
        self.assertFalse(WebhookDelivery.objects.exists())

    def test_trip_step_emits_for_parties(self):
        trip = Trip.objects.filter(status=Trip.Status.PLANNED).select_related("allocation__order").first()
        self.assertIsNotNone(trip)
        carrier_sub = self.subscribe(trip.allocation.carrier, ["trip.status_changed"])
        stranger = self.zl if trip.allocation.carrier_id != self.zl.id else self.pt
        self.subscribe(stranger, ["trip.status_changed"])
        with self.captureOnCommitCallbacks(execute=True):
            trip_services.arrive_loading(trip)
        d = WebhookDelivery.objects.get()
        self.assertEqual(d.subscription, carrier_sub)
        self.assertEqual(d.payload["data"]["trip"]["status"], Trip.Status.LOADING)
        with self.captureOnCommitCallbacks(execute=True):
            trip_services.load(trip, Decimal("24.80"), "T-1")
        self.assertEqual(WebhookDelivery.objects.filter(subscription=carrier_sub).count(), 2)  # статус (+вага не підписана)

    def test_order_publish_and_cancel_emit(self):
        order = Order.objects.get(pk=self.o1042.pk)
        order.pk, order.number, order.status = None, None, Order.Status.DRAFT
        order.save()  # копія 1042 без перевізників
        self.subscribe(order.customer, ["order.published", "order.cancelled"])
        from orders import services as order_services
        with self.captureOnCommitCallbacks(execute=True):
            order_services.publish(order)
        with self.captureOnCommitCallbacks(execute=True):
            trip_services.cancel_order(order, "Тестове скасування")
        events = list(WebhookDelivery.objects.order_by("id").values_list("event", flat=True))
        self.assertEqual(events, ["order.published", "order.cancelled"])
        self.assertEqual(WebhookDelivery.objects.order_by("id").last().payload["data"]["order"]["status"], "cancelled")


class SenderTests(Base):
    def setUp(self):
        self.sub = WebhookSubscription(company=self.agro, url="https://erp.example.com/hook?x=1",
                                       events=["order.published"])
        self.secret = self.sub.set_new_secret()
        self.sub.save()
        self.delivery = WebhookDelivery.objects.create(subscription=self.sub, company=self.agro,
                                                       event="order.published", payload={"data": {"a": 1}})

    def test_disabled_by_default_sends_nothing(self):
        with mock.patch.object(webhooks, "_http_post") as post:
            result = webhooks.send_due()
        post.assert_not_called()
        self.assertEqual(result, {"enabled": False, "pending": 1, "sent": 0, "failed": 0})
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.state, "pending")
        out = io.StringIO()
        call_command("send_webhooks", stdout=out)
        self.assertIn("вимкнено", out.getvalue())

    @override_settings(INTEGRATION_WEBHOOKS_ENABLED=True)
    def test_sends_signed_request(self):
        with mock.patch("socket.getaddrinfo", addrinfo(PUBLIC_IP)), \
                mock.patch.object(webhooks, "_http_post", return_value=(200, "ok")) as post:
            result = webhooks.send_due()
        self.assertEqual(result["sent"], 1)
        host, ip, port, path, body, headers = post.call_args.args
        self.assertEqual((host, ip, port, path), ("erp.example.com", PUBLIC_IP, 443, "/hook?x=1"))
        expected = hmac.new(self.secret.encode(), headers["X-Shliakh-Timestamp"].encode() + b"." + body,
                            hashlib.sha256).hexdigest()
        self.assertEqual(headers["X-Shliakh-Signature"], f"sha256={expected}")
        self.assertEqual(json.loads(body)["id"], str(self.delivery.event_id))
        self.delivery.refresh_from_db()
        self.assertEqual((self.delivery.state, self.delivery.attempts, self.delivery.last_status), ("sent", 1, 200))

    @override_settings(INTEGRATION_WEBHOOKS_ENABLED=True)
    def test_retries_then_fails(self):
        now = timezone.now()
        with mock.patch("socket.getaddrinfo", addrinfo(PUBLIC_IP)), \
                mock.patch.object(webhooks, "_http_post", return_value=(500, "boom")):
            webhooks.send_due(now=now)
            self.delivery.refresh_from_db()
            self.assertEqual((self.delivery.state, self.delivery.attempts), ("pending", 1))
            self.assertGreater(self.delivery.next_attempt_at, now)
            self.assertIn("500", self.delivery.last_error)
            self.assertEqual(webhooks.send_due(now=now)["pending"], 0)  # ще рано
            for i in range(webhooks.MAX_ATTEMPTS):
                webhooks.send_due(now=now + timedelta(days=2 * (i + 1)))
        self.delivery.refresh_from_db()
        self.assertEqual((self.delivery.state, self.delivery.attempts), ("failed", webhooks.MAX_ATTEMPTS))

    @override_settings(INTEGRATION_WEBHOOKS_ENABLED=True)
    def test_private_address_blocked_at_send_time(self):
        """DNS імені вказує всередину мережі (SSRF) — запиту немає."""
        for ip in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"):
            with mock.patch("socket.getaddrinfo", addrinfo(ip)), mock.patch.object(webhooks, "_http_post") as post:
                with self.assertRaises(webhooks.UnsafeUrl, msg=ip):
                    webhooks.check_url(self.sub.url)
                self.assertFalse(webhooks.deliver(self.delivery))
                post.assert_not_called()
        self.delivery.refresh_from_db()
        self.assertIn("приватн", self.delivery.last_error)

    def test_check_url_format(self):
        for bad in ("ftp://x.com", "http://x.com", "https://", "https://a.local/x", "https://x.com:8080/",
                    "https://[::1]/", "https://0.0.0.0/"):
            with self.assertRaises(webhooks.UnsafeUrl, msg=bad):
                webhooks.check_url(bad, resolve=False)
        self.assertEqual(webhooks.check_url("https://Erp.Example.com:8443/h", resolve=False)[:3],
                         ("erp.example.com", 8443, "/h"))


class AccountingAdapterTests(Base):
    def test_stub_by_default(self):
        system = accounting.get_accounting()
        self.assertEqual(system.name, "stub")
        invoice = Invoice.objects.first()
        result = system.export_invoice(self.agro, invoice)
        self.assertFalse(result.exported)
        self.assertEqual(result.payload["number"], invoice.number)
        self.assertIsInstance(result.payload["total"], str)
        trip = Trip.objects.filter(signed_consignee_at__isnull=False).first() or invoice.trip
        self.assertEqual(system.export_act(self.agro, trip).payload["ttn_number"], trip.ttn_number)
        self.assertEqual(system.export_trip(self.agro, trip).payload["id"], trip.id)
        self.assertEqual(system.import_counterparties(self.agro), [])

    def test_placeholders_not_connected(self):
        for name in ("bas", "medoc", "odoo"):
            with override_settings(INTEGRATION_ACCOUNTING_BACKEND=name):
                system = accounting.get_accounting()
                self.assertEqual(system.name, name)
                with self.assertRaises(NotConnected):
                    system.import_counterparties(self.agro)
