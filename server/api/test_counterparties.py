"""С-5 «Контрагенти»: лише компанії з договором-заявкою або рейсом, без IBAN і внутрішніх даних.

Демо-дані: замовник Агро-Схід; 1042 — Нива → термінал, перевізники Південьтранс-Агро
і Зерно-Логістик, пропозицію Дніпро-Карго відхилено; 1048 — відкрите, Зерно-Логістик
подав пропозицію; 1047 — одержувач Столичний млин.
"""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db.models import Q
from django.test import TestCase
from django.urls import reverse

from companies.models import Company, Membership
from orders.models import Offer, Order
from trips.models import Trip

AGRO = "logist@agro-shid.example"
PT = "dispatch@pivdentrans.example"
ZL = "dispatch@zernolog.example"
DK = "dispatch@dnipro-cargo.example"
NYVA = "agronom@nyva.example"
MLYN = "lab@stolychnyi-mlyn.example"


class CounterpartyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=io.StringIO())
        cls.o1042 = Order.objects.get(number=1042)
        cls.agro = cls.o1042.customer
        cls.nyva = cls.o1042.shipper
        cls.terminal = cls.o1042.consignee
        cls.pt = Company.objects.get(code="99000108")
        cls.zl = Company.objects.get(code="99000109")
        cls.dk = Membership.objects.get(user__email=DK).company
        cls.mlyn = Membership.objects.get(user__email=MLYN).company

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def listing(self):
        r = self.client.get(reverse("api:counterparties"))
        self.assertEqual(r.status_code, 200, r.content)
        return {c["id"]: c for c in r.json()}

    def detail(self, company):
        return self.client.get(reverse("api:counterparty", args=[company.pk]))

    def test_anonymous_gets_nothing(self):
        self.assertIn(self.client.get(reverse("api:counterparties")).status_code, (401, 403))
        self.assertIn(self.detail(self.pt).status_code, (401, 403))

    def test_customer_sees_all_sides_and_carriers(self):
        self.login(AGRO)
        data = self.listing()
        for c in (self.nyva, self.terminal, self.pt, self.zl, self.dk):
            self.assertIn(c.id, data, str(c))
        self.assertNotIn(self.agro.id, data)  # себе не показуємо
        pt = data[self.pt.id]
        self.assertEqual([r["code"] for r in pt["roles"]], ["carrier"])
        expected = Trip.objects.filter(allocation__carrier=self.pt, allocation__order__customer=self.agro) \
            .exclude(status=Trip.Status.CANCELLED)
        self.assertEqual(pt["trips_count"], expected.count())
        self.assertEqual(pt["last_trip"], str(max(expected.values_list("date", flat=True))))
        self.assertIn("average", pt["rating"])
        self.assertIsNone(data[self.nyva.id]["rating"])  # не перевізник — без рейтингу
        self.assertEqual(data[self.dk.id]["roles"][0]["label"], "перевізник")
        self.assertTrue(self.detail(self.pt).json()["reviews_visible"])
        self.assertFalse(self.detail(self.nyva).json()["reviews_visible"])

    def test_carrier_does_not_see_other_carriers(self):
        """Перевізники одного замовлення — конкуренти, а не контрагенти."""
        self.login(ZL)
        data = self.listing()
        self.assertEqual(set(data), {self.agro.id, self.nyva.id, self.terminal.id})
        self.assertEqual(self.detail(self.pt).status_code, 404)
        self.assertEqual(self.detail(self.dk).status_code, 404)

    def test_shipper_does_not_see_offer_only_carrier(self):
        """Пропозиції бачить лише замовник; відправник — лише перевізників із частиною."""
        self.login(NYVA)
        data = self.listing()
        self.assertIn(self.pt.id, data)
        self.assertNotIn(self.dk.id, data)
        self.assertEqual(self.detail(self.dk).status_code, 404)

    def test_stranger_is_404_even_by_direct_link(self):
        self.login(MLYN)
        data = self.listing()
        self.assertNotIn(self.nyva.id, data)
        for c in (self.nyva, self.pt, self.zl, self.terminal):
            self.assertEqual(self.detail(c).status_code, 404, str(c))
        self.assertEqual(self.client.get(reverse("api:counterparty", args=[999999])).status_code, 404)

    def test_new_company_has_no_counterparties(self):
        company = Company.objects.create(legal_form="ТОВ", name="Нова", code="12345678",
                                         legal_address="Київ", is_customer=True)
        user = get_user_model().objects.create_user("new@test.example", "s3cret-pass-1")
        Membership.objects.create(user=user, company=company, position="director", is_admin=True)
        self.client.force_login(user)
        self.assertEqual(self.listing(), {})
        self.assertEqual(self.detail(self.agro).status_code, 404)

    def test_card_hides_bank_and_internal_data(self):
        Company.objects.filter(pk=self.agro.pk).update(
            iban="UA213223130000026007233566001", bank_name="Банк", email="secret@agro.example")
        self.login(PT)
        r = self.detail(self.agro)
        self.assertEqual(r.status_code, 200, r.content)
        card = r.json()
        for key in ("iban", "bank_name", "vat_number", "blocked_at", "block_reason"):
            self.assertNotIn(key, card)
        self.assertNotIn("UA213223130000026007233566001", r.content.decode())
        self.assertEqual(card["code"], self.agro.code)
        self.assertEqual(card["legal_address"], self.agro.legal_address)
        by_number = {o["number"]: o for o in card["orders"]}
        self.assertTrue(by_number[1042]["can_open"])
        self.assertNotIn(1048, by_number)  # відкрите замовлення, де лише пропозиція
        self.assertEqual(card["email"], "secret@agro.example")  # e-mail компанії — партнерові видно
        # Лише свої рейси перевізника
        own = set(Trip.objects.filter(allocation__carrier=self.pt).values_list("id", flat=True))
        self.assertTrue(card["trips"])
        self.assertTrue({t["id"] for t in card["trips"]} <= own)
        self.assertNotIn("rate", card["orders"][0])  # без цін

    def test_offer_only_order_is_not_listed(self):
        """Лише пропозиція (тут — відхилена) контрагентом не робить; договір-заявка — робить."""
        self.login(DK)
        card = self.detail(self.agro).json()
        by_number = {o["number"]: o for o in card["orders"]}
        self.assertNotIn(1042, by_number)
        self.assertTrue(by_number[1036]["can_open"])

    def test_offer_only_company_is_not_a_counterparty(self):
        """Перевізник, що лише подав пропозицію, і замовник, якому її подали, одне одному не контрагенти."""
        carrier = Company.objects.create(legal_form="ТОВ", name="Лише пропозиція", code="12345679",
                                         legal_address="Київ", is_carrier=True)
        user = get_user_model().objects.create_user("offer@test.example", "s3cret-pass-1")
        Membership.objects.create(user=user, company=carrier, position="director", is_admin=True)
        Offer.objects.create(order=self.o1042, carrier=carrier, rate=1000, trips=1)
        Offer.objects.create(order=Order.objects.get(number=1048), carrier=carrier, rate=1000, trips=1)
        self.client.force_login(user)
        self.assertEqual(self.listing(), {})
        self.assertEqual(self.detail(self.agro).status_code, 404)
        self.login(AGRO)
        self.assertNotIn(carrier.id, self.listing())
        self.assertEqual(self.detail(carrier).status_code, 404)

    def test_order_without_contract_does_not_link_sides(self):
        """Замовлення без жодного договору-заявки ще не робить відправника й одержувача контрагентами."""
        o = Order.objects.get(number=1048)
        self.assertFalse(o.allocations.exists())
        self.login(AGRO)
        others = Order.objects.filter(allocations__isnull=False).filter(
            Q(shipper=o.shipper) | Q(consignee=o.shipper) | Q(customer=o.shipper)).filter(
            Q(customer=self.agro) | Q(shipper=self.agro) | Q(consignee=self.agro))
        if o.shipper_id != self.agro.id and not others.exists():
            self.assertNotIn(o.shipper_id, self.listing())
        for card in self.listing().values():
            detail = self.detail(Company.objects.get(pk=card["id"])).json()
            self.assertNotIn(1048, {x["number"] for x in detail["orders"]})

    def test_drafts_are_not_counted(self):
        Order.objects.filter(number=1047).update(status=Order.Status.DRAFT)
        self.login(MLYN)
        self.assertEqual(self.listing(), {})
