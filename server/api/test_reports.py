"""Звіти у запасному форматі CSV (?format=csv): доступ, кодування для Excel, суми лише тим, кому можна."""

import csv
import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from billing.models import Invoice
from companies.models import Membership
from trips.models import Trip

from .report_views import cell

AGRO = "logist@agro-shid.example"        # замовник 1042
ZL = "dispatch@zernolog.example"         # перевізник частини 1042
NYVA = "agronom@nyva.example"            # відправник 1042
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний до 1042


@override_settings(PLATFORM_FEE_PER_T="10")
class ReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.zl_trips = set(Trip.objects.filter(allocation__order__number=1042, allocation__carrier__code="99000109")
                           .values_list("ttn_number", flat=True))
        cls.all_1042 = set(Trip.objects.filter(allocation__order__number=1042).values_list("ttn_number", flat=True))

    def login(self, email):
        self.client.force_login(get_user_model().objects.get(email=email))

    def delivered(self) -> Trip:
        """Доставлений рейс замовника AGRO з виставленими рахунками."""
        agro = Membership.objects.get(user__email=AGRO).company
        return (Trip.objects.filter(status="delivered", allocation__order__customer=agro, invoices__isnull=False)
                .distinct().order_by("ttn_number").first())

    def bill(self, trip):
        """Рахунок і акт на фрахт перевізника з цієї ТТН (одержувач підписав приймання)."""
        from billing import freight_bills
        from django.utils import timezone

        Trip.objects.filter(pk=trip.pk, signed_consignee_at__isnull=True).update(signed_consignee_at=timezone.now())
        return freight_bills.create(trip.allocation.carrier, [trip.pk])

    def login_carrier(self, trip):
        m = Membership.objects.filter(company=trip.allocation.carrier, is_active=True).select_related("user").first()
        self.client.force_login(m.user)

    def get(self, report, **params):
        params.setdefault("format", "csv")  # тут — запасний формат CSV; Excel (.xlsx) — test_excel.py
        return self.client.get(reverse("api:report", args=[report]), params)

    def table(self, report, **params):
        r = self.get(report, **params)
        self.assertEqual(r.status_code, 200, getattr(r, "content", b"")[:300])
        raw = b"".join(r.streaming_content)
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "UTF-8 з BOM — щоб Excel не ламав кирилицю")
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter=";"))
        return rows[0], [dict(zip(rows[0], row)) for row in rows[1:]]

    def test_format_for_excel(self):
        self.login(AGRO)
        r = self.get("trips")
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment;", r["Content-Disposition"])
        self.assertIn(".csv", r["Content-Disposition"])
        header, rows = self.table("trips")
        self.assertEqual(header[0], "ТТН")
        delivered = next(x for x in rows if x["Статус"] == "Доставлено")
        self.assertRegex(delivered["Дата"], r"^\d\d\.\d\d\.\d{4}$")
        self.assertNotIn(".", delivered["Вивантажено, т"])  # десяткова кома
        self.assertIn(",", delivered["Фрахт, грн"])
        self.assertEqual(cell("=HYPERLINK(1)"), "'=HYPERLINK(1)")  # текст не стає формулою
        self.assertEqual(cell("-1"), "'-1")

    def test_trips_only_own_and_money_only_for_who_sees_price(self):
        self.login(AGRO)  # замовник: усі рейси свого замовлення з сумами
        header, rows = self.table("trips")
        self.assertTrue(self.all_1042 <= {x["ТТН"] for x in rows})
        self.assertTrue(all(x["Фрахт, грн"] for x in rows if x["ТТН"] in self.all_1042))

        self.login(ZL)  # перевізник: лише свої рейси, суми — свої
        header, rows = self.table("trips")
        ttns = {x["ТТН"] for x in rows}
        self.assertTrue(self.zl_trips <= ttns)
        self.assertFalse((self.all_1042 - self.zl_trips) & ttns)
        self.assertTrue(all(x["Фрахт, грн"] for x in rows))

        self.login(NYVA)  # відправник: як на екрані — машини до нього, виїхалі — у «Відвантажено»; сум немає
        header, rows = self.table("trips")
        _, shipped = self.table("trips", scope="shipped")
        working, history = {x["ТТН"] for x in rows}, {x["ТТН"] for x in shipped}
        self.assertFalse(working & history)
        self.assertTrue(self.all_1042 <= working | history)
        self.assertNotIn("Фрахт, грн", header)
        self.assertNotIn("Ставка, грн", header)

        self.login(MLYN)
        header, rows = self.table("trips")
        self.assertFalse(self.all_1042 & {x["ТТН"] for x in rows})

    def test_filters(self):
        self.login(AGRO)
        _, rows = self.table("trips", status="delivered")
        self.assertTrue(rows)
        self.assertEqual({x["Статус"] for x in rows}, {"Доставлено"})
        first = Trip.objects.filter(allocation__order__number=1042).order_by("date").first()
        _, rows = self.table("trips", date_from=first.date.isoformat(), date_to=first.date.isoformat())
        self.assertEqual({x["Дата"] for x in rows}, {first.date.strftime("%d.%m.%Y")})
        _, rows = self.table("trips", q=first.ttn_number)
        self.assertEqual([x["ТТН"] for x in rows], [first.ttn_number])
        self.assertEqual(self.get("trips", date_from="28.12.2026").status_code, 400)
        self.assertEqual(self.get("trips", status="flying").status_code, 400)
        self.assertEqual(self.get("nonsense").status_code, 404)

    def test_anonymous_gets_nothing(self):
        self.assertIn(self.get("trips").status_code, (401, 403))
        self.assertIn(self.get("invoices").status_code, (401, 403))

    def test_finance_commission_only_for_customer(self):
        self.login(AGRO)
        _, rows = self.table("finance")
        agro = Membership.objects.get(user__email=AGRO).company
        own = set(Trip.objects.filter(allocation__order__customer=agro).values_list("ttn_number", flat=True))
        mine = [x for x in rows if x["ТТН"] in own]
        self.assertTrue(mine)
        self.assertTrue(all(x["Роль"] == "замовник" and x["Плата платформи, грн"] for x in mine))
        self.assertTrue(all(x["Плата платформи, ставка"] == "10 грн/т" for x in mine))
        delivered = self.delivered()
        numbers = set(Invoice.objects.filter(trip=delivered).values_list("number", flat=True))
        row = next(x for x in rows if x["ТТН"] == delivered.ttn_number)
        self.assertEqual(set(row["Рахунки"].split(", ")), numbers)  # рахунок на послуги платформи
        bill = self.bill(delivered)
        _, rows = self.table("finance")
        row = next(x for x in rows if x["ТТН"] == delivered.ttn_number)
        self.assertEqual(set(row["Рахунки"].split(", ")), numbers | {bill.invoice_number})  # + рахунок на фрахт

        self.login_carrier(delivered)
        header, rows = self.table("finance")
        self.assertTrue(rows)
        self.assertTrue(all(x["Роль"] == "перевізник" and not x["Плата платформи, грн"]
                            and not x["Плата платформи, ставка"]
                            for x in rows))
        row = next(x for x in rows if x["ТТН"] == delivered.ttn_number)
        self.assertEqual(row["Рахунки"], bill.invoice_number)  # рахунок на комісію перевізнику не показуємо

        _, rows = self.table("finance", payment="paid")
        self.assertTrue(all(x["Стан оплати"] == "Виплачено перевізнику" for x in rows))
        self.assertEqual(self.get("finance", payment="lost").status_code, 400)

    def test_invoices_only_issuer_and_payer(self):
        delivered = self.delivered()
        bill = self.bill(delivered)
        freight_kind = f"Рахунок на фрахт (акт № {bill.act_number})"
        self.login(AGRO)
        _, rows = self.table("invoices")
        kinds = {x["Вид"] for x in rows if x["ТТН"] == delivered.ttn_number}
        self.assertEqual(kinds, {freight_kind, "Рахунок на послуги платформи"})
        row = next(x for x in rows if x["ТТН"] == delivered.ttn_number and x["Вид"] == freight_kind)
        self.assertIn(",", row["Сума, грн"])

        self.login_carrier(delivered)
        _, rows = self.table("invoices")
        self.assertEqual({x["Вид"] for x in rows}, {freight_kind})
        _, rows = self.table("invoices", kind="commission")
        self.assertEqual(rows, [])

        for who in (NYVA, MLYN):  # ні виставник, ні платник
            self.login(who)
            _, rows = self.table("invoices")
            self.assertNotIn(delivered.ttn_number, {x["ТТН"] for x in rows})
