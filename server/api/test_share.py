"""«Поділитися трекінгом» з кабінету (П-6)."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from audit.models import AuditEntry
from companies.models import Membership
from tracking.models import ShareLink
from trips.models import Trip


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
        for company in (self.shipper, self.consignee):
            self.login(company)
            self.assertEqual(self.client.post(self.url()).status_code, 200)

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
