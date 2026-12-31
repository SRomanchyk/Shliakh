"""Узгодження договору-заявки до підпису (хвиля 5): редакції, права, підпис, чинні умови."""

from decimal import Decimal

from audit.models import AuditEntry
from billing import services as billing
from companies.models import Membership
from notifications.models import Notification
from orders.models import Allocation, ContractRevision, Order
from trips.models import Trip

from . import test_roles
from .test_roles import AGRO, ZL, RolesBase

S = Allocation.ContractStatus
R = ContractRevision.Status


class NegotiationBase(RolesBase):
    def make_allocation(self) -> Allocation:
        """Нове опубліковане замовлення, пропозиція перевізника Зерно-Логістик на 4 рейси, прийнята."""
        order_id = test_roles.DealActionTests.create_published(self, AGRO).json()["id"]
        self.login(ZL)
        offer_id = self.post("market-offer", {"rate": "1750", "trips": 4}, order_id).json()["offer"]
        self.login(AGRO)
        alloc_id = self.post("offer-accept", {"trips": 4}, offer_id).json()["allocation"]
        return Allocation.objects.get(pk=alloc_id)

    def propose(self, who, allocation, terms, comment=""):
        self.login(who)
        return self.post("allocation-revision-propose", {"terms": terms, "comment": comment}, allocation.id)


class NegotiationFlowTests(NegotiationBase):
    def test_initial_revision_from_deal(self):
        a = self.make_allocation()
        self.login(AGRO)
        data = self.get("allocation-negotiation", a.id).json()
        self.assertEqual(data["current"]["number"], 1)
        self.assertEqual(data["current"]["terms"]["rate"], "1750.00")
        self.assertEqual(data["current"]["terms"]["trips"], "4")
        self.assertIsNone(data["pending"])
        self.assertTrue(data["can_negotiate"])  # логіст-адміністратор, бачить суми
        self.assertEqual(len(data["revisions"]), 1)

    def test_propose_accept_sign(self):
        a = self.make_allocation()
        r = self.propose(AGRO, a, {"rate": "1700", "payment_days": "5", "special_terms": "Пломби на люках",
                                   "loading_idle_rate": "400"}, "Ринкова ставка нижча")
        self.assertEqual(r.status_code, 201, r.content)
        pending = r.json()["pending"]
        self.assertEqual(pending["number"], 2)
        changed = {c["key"]: (c["old"], c["new"]) for c in pending["changes"]}
        self.assertEqual(changed["rate"], ("1750.00", "1700.00"))
        self.assertIn("special_terms", changed)
        # поки є непогоджена пропозиція — не підписують
        Membership.objects.filter(user__email=AGRO).update(can_sign=True)
        r = self.post("allocation-sign", None, a.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn("непогоджена", r.json()["detail"])
        # перевізник отримав сповіщення без сум
        n = Notification.objects.filter(company=self.zl, kind="contract_proposed").first()
        self.assertIsNotNone(n)
        self.assertNotIn("1700", n.text)
        # автор свою пропозицію не погоджує
        self.assertEqual(self.post("contract-revision-accept", {}, pending["id"]).status_code, 400)
        # керівник перевізника погоджує
        self.login(self.zl_director)
        r = self.post("contract-revision-accept", {}, pending["id"])
        self.assertEqual(r.status_code, 200, r.content)
        a.refresh_from_db()
        self.assertEqual(a.rate, Decimal("1700"))
        self.assertEqual(a.payment_days, 5)
        self.assertEqual(a.special_terms, "Пломби на люках")
        self.assertEqual(a.loading_idle_rate, Decimal("400"))
        self.assertIsNone(a.contract_loading_free_hours)  # не змінювали — як у замовленні
        self.assertEqual(r.json()["current"]["number"], 2)
        self.assertTrue(AuditEntry.objects.filter(action="contract_revision_accepted").exists())
        self.assertTrue(Notification.objects.filter(company=self.agro, kind="contract_decided").exists())
        # тепер можна підписати
        self.login(AGRO)
        self.assertEqual(self.post("allocation-sign", None, a.id).status_code, 200)
        self.login(self.zl_director)
        self.assertEqual(self.post("allocation-sign", None, a.id).status_code, 200)
        # документ показує чинну редакцію й нові умови
        doc = self.get("allocation-contract", a.id).json()
        self.assertEqual(doc["revision"]["number"], 2)
        self.assertEqual(doc["terms"]["payment_days"], 5)
        self.assertEqual(doc["terms"]["special_terms"], "Пломби на люках")
        # після підпису обома — змінювати не можна
        r = self.propose(self.zl_director, a, {"rate": "1800"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("підписано обома", r.json()["detail"])

    def test_reject_needs_comment_and_counter_proposal(self):
        a = self.make_allocation()
        rev = self.propose(AGRO, a, {"rate": "1600"}).json()["pending"]
        self.login(self.zl_director)
        self.assertEqual(self.post("contract-revision-reject", {"comment": ""}, rev["id"]).status_code, 400)
        r = self.post("contract-revision-reject", {"comment": "Не вистачить на пальне"}, rev["id"])
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["pending"])
        a.refresh_from_db()
        self.assertEqual(a.rate, Decimal("1750"))  # відхилено — умови без змін
        # нова пропозиція замовника, перевізник відповідає своєю редакцією
        rev = self.propose(AGRO, a, {"rate": "1650"}).json()["pending"]
        r = self.propose(self.zl_director, a, {"rate": "1700", "trips": "3"}, "Зустрічна")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(ContractRevision.objects.get(pk=rev["id"]).status, R.SUPERSEDED)
        counter = r.json()["pending"]
        # замовник погоджує зустрічну: рейсів менше → обсяг повертається на ринок
        self.login(AGRO)
        self.assertEqual(self.post("contract-revision-accept", {}, counter["id"]).status_code, 200)
        a.refresh_from_db()
        self.assertEqual((a.rate, a.trips), (Decimal("1700"), 3))
        self.assertEqual(a.order.status, Order.Status.PUBLISHED)

    def test_withdraw_own_only(self):
        a = self.make_allocation()
        rev = self.propose(AGRO, a, {"special_terms": "Без перевантажень"}).json()["pending"]
        self.login(self.zl_director)
        self.assertEqual(self.post("contract-revision-withdraw", {}, rev["id"]).status_code, 400)
        self.login(AGRO)
        self.assertEqual(self.post("contract-revision-withdraw", {}, rev["id"]).status_code, 200)
        self.assertEqual(ContractRevision.objects.get(pk=rev["id"]).status, R.WITHDRAWN)

    def test_nothing_changed_and_validation(self):
        a = self.make_allocation()
        r = self.propose(AGRO, a, {"rate": "1750"})
        self.assertEqual(r.status_code, 400)
        r = self.propose(AGRO, a, {"trips": "9"})  # у замовленні 4 рейси
        self.assertEqual(r.status_code, 400)
        self.assertIn("trips", r.json()["errors"])
        r = self.propose(AGRO, a, {"date_from": "2027-01-05", "date_to": "2027-01-01"})
        self.assertIn("date_to", r.json()["errors"])
        r = self.propose(AGRO, a, {"cargo_price_per_t": ""})  # кукурудза — ціна обов'язкова
        self.assertEqual(r.status_code, 400)

    def test_signature_reset_on_change_after_customer_signed(self):
        a = self.make_allocation()
        Membership.objects.filter(user__email=AGRO).update(can_sign=True)
        self.login(AGRO)
        self.assertEqual(self.post("allocation-sign", None, a.id).status_code, 200)
        rev = self.propose(self.zl_director, a, {"rate": "1800"}).json()["pending"]
        a.refresh_from_db()
        self.assertEqual(a.contract_status, S.SIGNED_CUSTOMER)  # поки пропозиція — підпис стоїть
        self.login(self.zl_director)
        self.assertEqual(self.post("allocation-sign", None, a.id).status_code, 400)
        self.login(AGRO)
        r = self.post("contract-revision-accept", {}, rev["id"])
        self.assertEqual(r.status_code, 200)
        a.refresh_from_db()
        self.assertEqual(a.contract_status, S.DRAFT)
        self.assertIn("скинуто", AuditEntry.objects.filter(action="contract_revision_accepted").first().message)


class NegotiationPermissionTests(NegotiationBase):
    def test_who_may_negotiate(self):
        a = self.make_allocation()
        # диспетчер-адміністратор перевізника сум не бачить — не пропонує й бачить узгодження без сум
        self.assertEqual(self.propose(ZL, a, {"rate": "1800"}).status_code, 403)
        # логіст перевізника без права підпису й не адміністратор — ні
        self.assertEqual(self.propose(self.zl_logist, a, {"rate": "1800"}).status_code, 403)
        # бухгалтер — ні
        self.assertEqual(self.propose(self.zl_accountant, a, {"rate": "1800"}).status_code, 403)
        # логіст із правом підпису — так
        Membership.objects.filter(user=self.zl_logist).update(can_sign=True)
        rev = self.propose(self.zl_logist, a, {"rate": "1800"}).json()["pending"]
        self.login(ZL)
        data = self.get("allocation-negotiation", a.id).json()
        self.assertFalse(data["can_negotiate"])
        self.assertIsNone(data["current"]["terms"]["rate"])
        self.assertIsNone(data["pending"]["terms"]["rate"])
        self.assertTrue(all(c["new"] is None for c in data["pending"]["changes"] if c["money"]))
        self.assertEqual(self.post("contract-revision-accept", {}, rev["id"]).status_code, 403)

    def test_other_company_not_found(self):
        a = self.make_allocation()
        self.login("dispatch@dnipro-cargo.example")  # інший перевізник
        self.assertEqual(self.get("allocation-negotiation", a.id).status_code, 404)
        self.assertEqual(self.propose("dispatch@dnipro-cargo.example", a, {"rate": "1"}).status_code, 404)
        rev = self.propose(AGRO, a, {"rate": "1700"}).json()["pending"]
        self.login("dispatch@dnipro-cargo.example")
        self.assertEqual(self.post("contract-revision-accept", {}, rev["id"]).status_code, 404)


class NegotiatedTermsUsedTests(RolesBase):
    def test_invoice_and_idle_use_accepted_revision(self):
        """Рахунок (фрахт) і простій рахуються за погодженою редакцією, а не за замовленням."""
        trip = Trip.objects.select_related("allocation__order").get(pk=self.trip.pk)
        a = trip.allocation
        Allocation.objects.filter(pk=a.pk).update(contract_status=S.DRAFT)  # договір знову на узгодженні
        self.login(self.agro_director)
        r = self.post("allocation-revision-propose", {"terms": {"rate": "2000", "loading_idle_rate": "999",
                                                                "loss_norm_percent": "0.25"}}, a.id)
        self.assertEqual(r.status_code, 201, r.content)
        self.login(self.zl_director)
        self.assertEqual(self.post("contract-revision-accept", {}, r.json()["pending"]["id"]).status_code, 200)
        trip = Trip.objects.select_related("allocation__order").get(pk=self.trip.pk)
        amounts = billing.amounts(trip)
        self.assertEqual(amounts["freight"], (Decimal("2000") * (amounts["freight_weight_t"] or trip.planned_t)).quantize(Decimal("0.01")))
        from trips.services import idle_time
        self.assertEqual(idle_time(trip)["loading"]["rate"], Decimal("999"))
        self.assertEqual(trip.allocation.loss_norm_percent, Decimal("0.25"))
        self.assertNotEqual(trip.order.loss_norm_percent, Decimal("0.25"))
