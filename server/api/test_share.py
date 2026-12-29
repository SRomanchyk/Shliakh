"""«Поділитися трекінгом» з кабінету (П-6)."""

import datetime
import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEntry
from companies.models import Membership
from tracking.models import ShareLink
from trips.models import Trip, TripEvent


class ShareTrackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.filter(status=Trip.Status.IN_TRANSIT).select_related("allocation__order").first()
        ShareLink.objects.filter(trip=cls.trip).delete()
        o = cls.trip.order
        cls.customer, cls.shipper, cls.consignee = o.customer, o.shipper, o.consignee
        cls.carrier = cls.trip.allocation.carrier

    def login(self, company):
        user = Membership.objects.filter(company=company, is_active=True).first().user
        self.client.force_login(user)

    def url(self, trip=None):
        return reverse("api:trip-share", args=[(trip or self.trip).pk])

    def test_customer_creates_link_once_and_it_opens(self):
        self.login(self.customer)
        self.assertIsNone(self.client.get(self.url()).json()["path"])
        r = self.client.post(self.url())
        self.assertEqual(r.status_code, 200, r.content)
        path = r.json()["path"]
        self.assertTrue(path.startswith("/t/"))
        self.assertEqual(self.client.post(self.url()).json()["path"], path)  # те саме посилання
        self.assertEqual(self.client.get(self.url()).json()["path"], path)
        self.assertEqual(AuditEntry.objects.filter(action="share_link", object_id=str(self.trip.pk)).count(), 1)
        self.client.logout()
        token = path.strip("/").split("/")[-1]
        self.assertEqual(self.client.get(f"/api/tracking/{token}/").status_code, 200)  # дані без входу

    def test_shipper_and_consignee_can_share(self):
        # Машина в дорозі: ділиться одержувач (до нього їде); відправник — лише доки машина в нього
        self.login(self.consignee)
        self.assertEqual(self.client.post(self.url()).status_code, 200)
        loading = Trip.objects.filter(status=Trip.Status.LOADING, allocation__order__shipper=self.shipper).exclude(
            allocation__order__customer=self.shipper).first()
        self.login(self.shipper)
        self.assertEqual(self.client.post(self.url(loading)).status_code, 200)
        if self.shipper.pk not in (self.customer.pk, self.consignee.pk):
            self.assertEqual(self.client.post(self.url()).status_code, 403)

    def test_carrier_and_outsider_cannot(self):
        self.login(self.carrier)
        self.assertEqual(self.client.post(self.url()).status_code, 403)
        outsider = Membership.objects.exclude(
            company__in=[self.customer, self.shipper, self.consignee, self.carrier]
        ).filter(is_active=True).first().user
        self.client.force_login(outsider)
        self.assertEqual(self.client.post(self.url()).status_code, 404)
        self.assertFalse(ShareLink.objects.filter(trip=self.trip).exists())

    def test_only_while_tracking_visible(self):
        planned = Trip.objects.filter(
            status=Trip.Status.PLANNED, allocation__order__customer=self.customer).first()
        self.login(self.customer)
        r = self.client.post(self.url(planned))
        self.assertEqual(r.status_code, 403)
        self.assertIn("завантаження", r.json()["detail"])
        self.assertFalse(self.client.get(self.url(planned)).json()["can_share"])


class ShareLinkLifetimeTests(TestCase):
    """Посилання гасне через 3 дні після доставки чи скасування; його можна відкликати (рішення 28.12.2026)."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.filter(status=Trip.Status.IN_TRANSIT).select_related("allocation__order").first()
        ShareLink.objects.filter(trip=cls.trip).delete()
        cls.customer = cls.trip.order.customer
        cls.carrier = cls.trip.allocation.carrier

    def setUp(self):
        self.link = ShareLink.objects.create(trip=self.trip)

    def login(self, company):
        self.client.force_login(Membership.objects.filter(company=company, is_active=True).first().user)

    def public(self, token=None):
        return self.client.get(f"/api/tracking/{token or self.link.token}/")

    def deliver(self, days_ago):
        Trip.objects.filter(pk=self.trip.pk).update(
            status=Trip.Status.DELIVERED, delivered_at=timezone.now() - datetime.timedelta(days=days_ago))
        self.link.refresh_from_db()

    def test_works_during_trip_and_three_days_after_delivery(self):
        self.assertIsNone(self.link.expires_at())
        self.assertEqual(self.public().status_code, 200)
        self.deliver(days_ago=2)
        self.assertFalse(self.link.is_expired())
        self.assertEqual(self.public().status_code, 200)
        self.login(self.customer)
        state = self.client.get(reverse("api:trip-share", args=[self.trip.pk])).json()
        self.assertEqual(state["path"], self.link.path)  # картка ще показує посилання й до коли діє
        self.assertTrue(state["can_revoke"])
        self.assertFalse(state["can_share"])
        self.assertIsNotNone(state["expires_at"])

    def test_closed_after_three_days(self):
        self.deliver(days_ago=3)
        self.assertTrue(self.link.is_expired())
        self.client.logout()
        r = self.public()
        self.assertEqual(r.status_code, 410)
        self.assertTrue(r.json()["closed"])
        self.assertIn("Рейс завершено", r.json()["detail"])
        self.assertNotIn("ttn", r.json())  # жодних даних рейсу
        self.login(self.customer)
        state = self.client.get(reverse("api:trip-share", args=[self.trip.pk])).json()
        self.assertEqual((state["path"], state["can_revoke"]), (None, False))

    @override_settings(TRACKING_LINK_DAYS_AFTER_CLOSE=1)
    def test_days_from_setting(self):
        self.deliver(days_ago=1)
        self.assertEqual(self.public().status_code, 410)

    def test_cancelled_trip_closes_too(self):
        TripEvent.objects.create(trip=self.trip, kind=TripEvent.Kind.STATUS, status=Trip.Status.CANCELLED,
                                 at=timezone.now() - datetime.timedelta(days=4))
        Trip.objects.filter(pk=self.trip.pk).update(status=Trip.Status.CANCELLED, delivered_at=None)
        self.assertEqual(self.public().status_code, 410)

    def test_revoke_then_create_new(self):
        old = self.link.token
        self.login(self.customer)
        r = self.client.delete(reverse("api:trip-share", args=[self.trip.pk]))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["path"], r.json()["can_revoke"]), (None, False))
        self.assertTrue(AuditEntry.objects.filter(action="share_link_revoked", object_id=str(self.trip.pk)).exists())
        self.client.logout()
        r = self.public(old)
        self.assertEqual(r.status_code, 404)
        self.assertIn("відкликали", r.json()["detail"])
        self.login(self.customer)
        new = self.client.post(reverse("api:trip-share", args=[self.trip.pk])).json()["path"]
        self.assertNotIn(old, new)
        self.client.logout()
        self.assertEqual(self.public(new.strip("/").split("/")[-1]).status_code, 200)

    def test_carrier_and_outsider_cannot_revoke(self):
        self.login(self.carrier)
        self.assertEqual(self.client.delete(reverse("api:trip-share", args=[self.trip.pk])).status_code, 403)
        outsider = Membership.objects.exclude(
            company__in=[self.customer, self.trip.order.shipper, self.trip.order.consignee, self.carrier]
        ).filter(is_active=True).first().user
        self.client.force_login(outsider)
        self.assertEqual(self.client.delete(reverse("api:trip-share", args=[self.trip.pk])).status_code, 404)
        self.assertTrue(ShareLink.objects.filter(pk=self.link.pk).exists())

    def test_unknown_token_json_404(self):
        r = self.public("no-such-token")
        self.assertEqual(r.status_code, 404)
        self.assertTrue(r.json()["closed"])

    def test_old_server_address_redirects_even_when_closed(self):
        self.deliver(days_ago=5)
        r = self.client.get(f"/t/{self.link.token}/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].endswith(f"/t/{self.link.token}"))
