"""Рахунки на фрахт і комісію, сума словами."""

import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from companies.models import Company
from trips import services as trip_services
from trips.models import Trip

from . import invoices, services
from .models import Invoice
from .words import amount_in_words, number_in_words, plural

AGRO = "logist@agro-shid.example"        # замовник
PT = "dispatch@pivdentrans.example"      # перевізник рейсів 1042/01…05
DK = "dispatch@dnipro-cargo.example"     # перевізник рейсів 1036
TERMINAL = "terminal@chzt.example"       # одержувач
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний

PLATFORM = {
    "PLATFORM_LEGAL_NAME": "ТОВ «Тест-Платформа»", "PLATFORM_CODE": "12345678",
    "PLATFORM_ADDRESS": "м. Київ, вул. Тестова, 1", "PLATFORM_IBAN": "UA213223130000026007233566001",
    "PLATFORM_BANK": "АТ «Тестбанк»",
}


class WordsTests(SimpleTestCase):
    def test_plural(self):
        forms = ("гривня", "гривні", "гривень")
        for n, f in [(1, 0), (2, 1), (4, 1), (5, 2), (11, 2), (14, 2), (21, 0), (22, 1), (25, 2), (111, 2),
                     (101, 0), (0, 2)]:
            self.assertEqual(plural(n, forms), forms[f], n)

    def test_numbers(self):
        self.assertEqual(number_in_words(0), "нуль")
        self.assertEqual(number_in_words(1), "один")
        self.assertEqual(number_in_words(1, feminine=True), "одна")
        self.assertEqual(number_in_words(2, feminine=True), "дві")
        self.assertEqual(number_in_words(15), "п'ятнадцять")
        self.assertEqual(number_in_words(240), "двісті сорок")
        self.assertEqual(number_in_words(1000), "одна тисяча")
        self.assertEqual(number_in_words(2001), "дві тисячі один")
        self.assertEqual(number_in_words(11000), "одинадцять тисяч")
        self.assertEqual(number_in_words(1_000_000), "один мільйон")
        self.assertEqual(number_in_words(2_512_342, feminine=True),
                         "два мільйони п'ятсот дванадцять тисяч триста сорок дві")

    def test_amounts(self):
        self.assertEqual(amount_in_words(Decimal("0")), "Нуль гривень 00 копійок")
        self.assertEqual(amount_in_words(Decimal("1.01")), "Одна гривня 01 копійка")
        self.assertEqual(amount_in_words(Decimal("22.03")), "Двадцять дві гривні 03 копійки")
        self.assertEqual(amount_in_words("12500.5"), "Дванадцять тисяч п'ятсот гривень 50 копійок")
        self.assertEqual(amount_in_words(Decimal("48808.50")),
                         "Сорок вісім тисяч вісімсот вісім гривень 50 копійок")
        self.assertEqual(amount_in_words(Decimal("1464.255")),
                         "Одна тисяча чотириста шістдесят чотири гривні 26 копійок")


@override_settings(PLATFORM_FEE_PER_T="10")
class InvoiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=1)
        cls.moving = Trip.objects.get(allocation__order__number=1042, seq=9)

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def get_invoice(self, kind, trip=None):
        return self.client.get(reverse("api:trip-invoice", args=[(trip or self.trip).id, kind]))

    def test_issued_on_delivery_with_final_amounts(self):
        """Рахунки з'являються, щойно рейс доставлено, і суми — за фактичною вагою."""
        inv = {i.kind: i for i in self.trip.invoices.all()}
        self.assertEqual(set(inv), {Invoice.Kind.FREIGHT, Invoice.Kind.COMMISSION})
        a = services.amounts(self.trip)
        self.assertTrue(a["final"])
        self.assertEqual(inv["freight"].total, a["freight"])
        self.assertEqual(inv["freight"].issuer, self.trip.allocation.carrier)
        self.assertEqual(inv["freight"].payer, self.trip.allocation.order.customer)
        self.assertEqual(inv["freight"].quantity, self.trip.unloaded_t)
        self.assertEqual(inv["commission"].total, a["commission"])
        self.assertEqual((inv["commission"].quantity, inv["commission"].unit, inv["commission"].price),
                         (self.trip.unloaded_t, "т", Decimal("10.00")))  # тонни × 10 грн
        self.assertEqual(inv["commission"].total, services.money(10 * self.trip.unloaded_t))
        self.assertIsNone(inv["commission"].issuer)
        self.assertFalse(self.moving.invoices.exists())

    def test_numbers_sequential_per_issuer_and_year(self):
        pt = Company.objects.get(code="99000108")
        seqs = list(Invoice.objects.filter(issuer=pt).order_by("seq").values_list("seq", flat=True))
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
        platform = list(Invoice.objects.filter(issuer__isnull=True).order_by("seq").values_list("seq", flat=True))
        self.assertEqual(platform, list(range(1, len(platform) + 1)))
        i = Invoice.objects.filter(issuer=pt).first()
        self.assertEqual(i.number, f"{i.seq}/{i.date:%y}")

    def test_issue_is_idempotent_and_number_frozen(self):
        before = {i.kind: (i.number, i.total) for i in self.trip.invoices.all()}
        Trip.objects.filter(pk=self.trip.pk).update(unloaded_t=Decimal("20"))
        trip = Trip.objects.get(pk=self.trip.pk)
        invoices.issue_invoices(trip)
        trip.save(update_fields=["status"])  # повторний сигнал
        after = {i.kind: (i.number, i.total) for i in trip.invoices.all()}
        self.assertEqual(before, after)

    def test_late_issue_for_old_trip_continues_numbering(self):
        Invoice.objects.filter(trip=self.trip).delete()
        pt = self.trip.allocation.carrier
        last = max(Invoice.objects.filter(issuer=pt).values_list("seq", flat=True))
        self.login(AGRO)
        r = self.get_invoice("freight")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Invoice.objects.get(trip=self.trip, kind="freight").seq, last + 1)

    def test_vat_extracted_for_vat_payer(self):
        carrier = self.moving.allocation.carrier
        Company.objects.filter(pk=carrier.pk).update(is_vat_payer=True, vat_number="123456789012")
        trip = Trip.objects.get(pk=self.moving.pk)
        trip_services.load(trip, Decimal("24.8"))
        trip_services.arrive_unloading(trip)
        trip_services.deliver(trip, Decimal("24.6"))
        i = trip.invoices.get(kind="freight")
        self.assertTrue(i.vat_payer)
        self.assertEqual(i.vat, services.money(i.total / 6))
        self.assertEqual(trip.invoices.get(kind="commission").vat, Decimal("0.00"))

    def test_access_issuer_and_payer_only(self):
        self.login(AGRO)  # замовник — платник обох
        r = self.client.get(reverse("api:trip-invoices", args=[self.trip.id])).json()
        self.assertEqual([i["kind"] for i in r["invoices"]], ["freight", "commission"])
        self.assertEqual(self.get_invoice("commission").status_code, 200)
        self.login(PT)  # перевізник — лише свій рахунок на фрахт
        r = self.client.get(reverse("api:trip-invoices", args=[self.trip.id])).json()
        self.assertEqual([i["kind"] for i in r["invoices"]], ["freight"])
        self.assertEqual(self.get_invoice("freight").status_code, 200)
        self.assertEqual(self.get_invoice("commission").status_code, 404)
        for email in (TERMINAL, DK):  # одержувач рейсу й чужий перевізник
            self.login(email)
            self.assertEqual(self.get_invoice("freight").status_code, 404, email)
            self.assertEqual(self.get_invoice("commission").status_code, 404, email)
        self.login(MLYN)
        self.assertEqual(self.client.get(reverse("api:trip-invoices", args=[self.trip.id])).status_code, 404)

    def test_not_issued_before_delivery(self):
        self.login(AGRO)
        r = self.get_invoice("freight", self.moving)
        self.assertEqual(r.status_code, 404)
        self.assertIn("доставлено", r.json()["detail"])
        r = self.client.get(reverse("api:trip-invoices", args=[self.moving.id])).json()
        self.assertFalse(r["available"])
        self.assertEqual(r["invoices"], [])

    def test_document_fields_and_words(self):
        self.login(AGRO)
        d = self.get_invoice("freight").json()
        self.assertEqual(d["payer"]["code"], self.trip.allocation.order.customer.code)
        self.assertEqual(d["issuer"]["code"], self.trip.allocation.carrier.code)
        self.assertIn(self.trip.ttn_number, d["description"])
        self.assertEqual(d["total_in_words"], amount_in_words(Decimal(str(d["total"]))))

    def test_platform_requisites_not_configured(self):
        self.login(AGRO)
        with override_settings(**{k: "" for k in PLATFORM}):
            d = self.get_invoice("commission").json()
        self.assertTrue(d["issuer_is_platform"])
        self.assertFalse(d["issuer"]["configured"])

    @override_settings(**PLATFORM)
    def test_platform_requisites_from_settings(self):
        self.login(AGRO)
        d = self.get_invoice("commission").json()
        self.assertTrue(d["issuer"]["configured"])
        self.assertEqual(d["issuer"]["code"], "12345678")
        self.assertEqual(d["issuer"]["iban"], PLATFORM["PLATFORM_IBAN"])
