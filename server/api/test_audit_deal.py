"""Журнал ключових дій угоди (ОП-5): хто діяв і для якої компанії."""

from django.test import TestCase

from audit.models import AuditEntry
from fleet.models import Tractor
from orders.models import Allocation, Order

from . import test_actions as base  # модулем, щоб тести base не запускалися вдруге

AGRO, ZL = base.AGRO, base.ZL


class DealAuditTests(TestCase):
    setUpTestData = base.DealFlowTests.__dict__["setUpTestData"]
    login = base.DealFlowTests.login
    post = base.DealFlowTests.post
    order_payload = base.DealFlowTests.order_payload
    create_published = base.DealFlowTests.create_published

    def entry(self, action) -> AuditEntry:
        e = AuditEntry.objects.filter(action=action).select_related("user", "company").first()
        self.assertIsNotNone(e, f"немає запису {action}")
        return e

    def test_whole_deal_is_journaled(self):
        order = self.create_published()
        e = self.entry("order_published")
        self.assertEqual((e.company, e.user.email), (order.customer, AGRO))
        self.assertIn(f"№{order.number}", e.message)

        self.login(ZL)
        offer_id = self.post("market-offer", {"rate": "1750", "trips": 2}, order.id).json()["offer"]
        self.assertEqual(self.entry("offer_made").company.code, "99000109")
        self.post("offer-withdraw", None, offer_id)
        self.assertEqual(self.entry("offer_withdrawn").object_id, str(offer_id))
        offer_id = self.post("market-offer", {"rate": "1750", "trips": 4}, order.id).json()["offer"]

        self.login(AGRO)
        allocation_id = self.post("offer-accept", {"trips": 4}, offer_id).json()["allocation"]
        e = self.entry("offer_accepted")
        self.assertEqual((e.company, e.object_id), (order.customer, str(allocation_id)))

        self.post("allocation-sign", None, allocation_id)
        self.login(ZL)
        self.post("allocation-sign", None, allocation_id)
        signs = list(AuditEntry.objects.filter(action="contract_signed").order_by("id"))
        self.assertEqual([s.company.code for s in signs], [order.customer.code, "99000109"])
        self.assertIn("підписано обома", signs[1].message)

        tractor = Tractor.objects.filter(carrier__code="99000109").first()
        trip_id = self.post("trip-create", {"allocation": allocation_id, "tractor": tractor.id,
                                            "date": "2026-12-29"}).json()["id"]
        self.assertEqual(self.entry("trip_created").object_id, str(trip_id))
        self.assertEqual(self.post("trip-cancel", None, trip_id).status_code, 200)
        self.assertEqual(self.entry("trip_cancelled").company.code, "99000109")

        trip_id = self.post("trip-create", {"allocation": allocation_id, "tractor": tractor.id,
                                            "date": "2026-12-30"}).json()["id"]
        self.login(AGRO)
        self.assertEqual(self.post("trip-reserve", None, trip_id).status_code, 200)
        e = self.entry("payment_reserved")
        self.assertEqual(e.company, order.customer)
        self.assertIn("грн", e.message)
        self.assertEqual(Allocation.objects.get(pk=allocation_id).contract_status, Allocation.ContractStatus.SIGNED)

    def test_failed_action_not_journaled(self):
        order = self.create_published()
        self.assertEqual(self.post("order-publish", None, order.id).status_code, 400)  # уже опубліковано
        self.assertEqual(AuditEntry.objects.filter(action="order_published").count(), 1)
        self.assertEqual(Order.objects.get(pk=order.pk).status, Order.Status.PUBLISHED)
