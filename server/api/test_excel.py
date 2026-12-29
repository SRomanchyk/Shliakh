"""Вивантаження реєстрів в Excel (.xlsx): файл відкривається, числа — числа, дати — дати, права й фільтри."""

import datetime
import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from companies.models import Membership
from fleet.models import Driver, Tractor
from orders.models import Order
from points.models import Point
from trips.models import Dispute, Trip
from trips.services import refresh_dispute_flag

from .export import TEXT, XLSX_TYPE, _xlsx_value

User = get_user_model()
P = Membership.Position

AGRO = "logist@agro-shid.example"        # замовник 1042
ZL = "dispatch@zernolog.example"         # перевізник частини 1042 (диспетчер)
NYVA = "agronom@nyva.example"            # відправник 1042
MLYN = "lab@stolychnyi-mlyn.example"     # не причетний до 1042


@override_settings(PLATFORM_COMMISSION_PERCENT="3")
class ExcelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.zl = Membership.objects.get(user__email=ZL).company
        cls.agro = Membership.objects.get(user__email=AGRO).company
        cls.zl_trips = set(Trip.objects.filter(allocation__order__number=1042, allocation__carrier=cls.zl)
                           .values_list("ttn_number", flat=True))
        cls.all_1042 = set(Trip.objects.filter(allocation__order__number=1042).values_list("ttn_number", flat=True))

    def login(self, who):
        self.client.force_login(who if isinstance(who, User) else User.objects.get(email=who))

    def colleague(self, email, company, position):
        user = User.objects.create_user(email=email, password="x", first_name="Колега")
        Membership.objects.create(user=user, company=company, position=position)
        return user

    def get(self, report, **params):
        return self.client.get(reverse("api:report", args=[report]), params)

    def book(self, report, **params):
        r = self.get(report, **params)
        self.assertEqual(r.status_code, 200, getattr(r, "content", b"")[:300])
        self.assertEqual(r["Content-Type"], XLSX_TYPE)
        self.assertRegex(r["Content-Disposition"], rf'attachment; filename="shliakh-[a-z]+-\d{{4}}-\d\d-\d\d\.xlsx"')
        self.assertEqual(r["Cache-Control"], "no-store")
        return load_workbook(io.BytesIO(b"".join(r.streaming_content)))

    def sheet(self, report, name=None, **params):
        """Аркуш як (заголовки, рядки-словники) і сам аркуш."""
        wb = self.book(report, **params)
        ws = wb[name] if name else wb.worksheets[0]
        values = list(ws.iter_rows(values_only=True))
        header = list(values[0])
        return header, [dict(zip(header, row)) for row in values[1:]], ws

    # --- Формат ---------------------------------------------------------------------------------

    def test_trips_file_has_real_numbers_dates_and_header(self):
        self.login(AGRO)
        header, rows, ws = self.sheet("trips")
        self.assertEqual(ws.title, "Рейси")
        self.assertEqual(header[0], "ТТН")
        self.assertEqual(ws.freeze_panes, "A2")
        self.assertTrue(ws["A1"].font.b)
        self.assertEqual(ws.auto_filter.ref, f"A1:{ws.cell(1, len(header)).column_letter}{len(rows) + 1}")
        self.assertGreater(ws.column_dimensions["A"].width, 10)
        delivered = next(x for x in rows if x["Статус"] == "Доставлено")
        self.assertIsInstance(delivered["Дата"], datetime.datetime)  # дата Excel, не текст
        self.assertIsInstance(delivered["Вивантажено, т"], (int, float))
        self.assertIsInstance(delivered["Фрахт, грн"], (int, float))
        self.assertIsInstance(delivered["Замовлення"], int)
        row = next(r for r in ws.iter_rows(min_row=2) if r[header.index("Статус")].value == "Доставлено")
        self.assertEqual(row[header.index("Дата")].number_format, "DD.MM.YYYY")
        self.assertEqual(row[header.index("Фрахт, грн")].number_format, "#,##0.00")
        self.assertEqual(row[header.index("Вивантажено, т")].number_format, "#,##0.000")

    def test_text_never_becomes_formula(self):
        trip = Trip.objects.filter(allocation__order__number=1042).order_by("ttn_number").first()
        order = trip.allocation.order
        order.cargo_name = '=HYPERLINK("http://evil","клік")'
        order.save(update_fields=["cargo_name"])
        self.login(AGRO)
        header, rows, ws = self.sheet("trips", q=trip.ttn_number)
        cell = ws.cell(2, header.index("Вантаж") + 1)
        self.assertEqual(cell.data_type, "s")  # рядок, а не формула
        self.assertEqual(cell.value, '=HYPERLINK("http://evil","клік")')
        self.assertTrue(cell.quotePrefix)
        # +, -, @ на початку тексту — теж текст із «префіксом лапки»; керівні символи прибираються
        wb = Workbook(write_only=True)
        ws = wb.create_sheet("x")
        for value in ("+380 Нива", "-1", "@SUM(A1)"):
            c = _xlsx_value(ws, value, TEXT)
            self.assertEqual((c.value, c.data_type, c.quotePrefix), (value, "s", True))
        self.assertEqual(_xlsx_value(ws, "Нива\x07\nТОВ", TEXT), "Нива ТОВ")

    def test_csv_stays_as_fallback_and_unknown_format_is_400(self):
        self.login(AGRO)
        r = self.get("trips", format="csv")
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn(".csv", r["Content-Disposition"])
        self.assertEqual(self.get("trips", format="pdf").status_code, 400)
        r = self.get("trips", date_from="вчора")
        self.assertEqual(r.status_code, 400)
        self.assertIn("РРРР-ММ-ДД", r.json()["detail"])  # помилка — JSON із поясненням, не файл

    # --- Права ----------------------------------------------------------------------------------

    def test_dispatcher_gets_file_without_money(self):
        self.colleague("director@zernolog.example", self.zl, P.DIRECTOR)  # ZL — уже не з однієї людини
        self.login(ZL)
        header, rows, _ = self.sheet("trips")
        self.assertTrue(self.zl_trips <= {x["ТТН"] for x in rows})
        self.assertFalse((self.all_1042 - self.zl_trips) & {x["ТТН"] for x in rows})  # чужих рейсів немає
        for col in ("Фрахт, грн", "Ставка, грн", "Простій разом, грн"):
            self.assertNotIn(col, header)
        header, _, _ = self.sheet("orders")
        self.assertNotIn("Бюджет, грн", header)
        self.assertNotIn("Ставка за договором, грн", header)
        self.assertEqual(self.get("finance").status_code, 403)
        self.assertEqual(self.get("invoices").status_code, 403)

    def test_open_disputes_column(self):
        trip = Trip.objects.filter(allocation__order__number=1042, status="delivered").order_by("ttn_number").first()
        Dispute.objects.create(trip=trip, opened_company=self.agro, opened_role="customer", reason="shortage",
                               description="Недостача")
        refresh_dispute_flag(trip.pk)  # позначка рейсу (агент 1): лічильник відкритих спорів
        self.login(AGRO)
        _, rows, _ = self.sheet("trips", q=trip.ttn_number)
        self.assertEqual(rows[0]["Відкриті спори"], 1)

    def test_finance_and_invoices_are_xlsx(self):
        self.login(AGRO)
        header, rows, ws = self.sheet("finance")
        self.assertEqual(ws.title, "Фінанси")
        mine = [x for x in rows if x["Роль"] == "замовник"]
        self.assertTrue(mine)
        self.assertTrue(all(isinstance(x["Фрахт, грн"], (int, float)) for x in mine))
        header, rows, ws = self.sheet("invoices")
        self.assertEqual(ws.title, "Рахунки")
        self.assertTrue(rows)
        self.assertTrue(all(isinstance(x["Сума, грн"], (int, float)) for x in rows))

    # --- Замовлення -----------------------------------------------------------------------------

    def test_orders_registry_rights_and_filters(self):
        self.login(AGRO)
        header, rows, _ = self.sheet("orders")
        numbers = {x["№"] for x in rows}
        self.assertIn(1042, numbers)
        self.assertEqual(numbers, set(Order.objects.filter(customer=self.agro).values_list("number", flat=True)))
        row = next(x for x in rows if x["№"] == 1042)
        self.assertIsInstance(row["Обсяг, т"], (int, float))
        self.assertIsInstance(row["Завантаження з"], datetime.datetime)
        self.assertIn("Бюджет, грн", header)
        # Фільтр статусу й пошук — як на екрані
        status = Order.objects.get(number=1042).status
        _, rows, _ = self.sheet("orders", status=status)
        self.assertTrue(rows and all(x["Статус"] == Order.objects.get(number=1042).get_status_display() for x in rows))
        _, rows, _ = self.sheet("orders", q="1042")
        self.assertEqual([x["№"] for x in rows], [1042])
        self.assertEqual(self.get("orders", status="lost").status_code, 400)

        self.login(MLYN)  # не причетний до 1042
        _, rows, _ = self.sheet("orders")
        self.assertNotIn(1042, {x["№"] for x in rows})

        self.login(NYVA)  # відправник: замовлення бачить, сум немає
        header, rows, _ = self.sheet("orders", role="shipper")
        self.assertIn(1042, {x["№"] for x in rows})
        row = next(x for x in rows if x["№"] == 1042)
        self.assertIsNone(row.get("Бюджет, грн"))
        self.assertIsNone(row.get("Ставка за договором, грн"))

    def test_carrier_sees_only_own_part_of_order(self):
        order = Order.objects.get(number=1042)
        others = {str(a.carrier) for a in order.allocations.exclude(carrier=self.zl)}
        self.login(ZL)  # компанія з однієї людини — бачить суми своєї частини
        _, rows, _ = self.sheet("orders")
        row = next(x for x in rows if x["№"] == 1042)
        own = order.allocations.filter(carrier=self.zl)
        self.assertEqual(row["Рейсів за договорами"], sum(a.trips for a in own))
        for name in others:
            self.assertNotIn(name, row["Перевізники"] or "")
        self.assertIsNone(row["Бюджет, грн"])  # бюджет — лише замовнику
        if own.count() == 1:
            self.assertEqual(Decimal(str(row["Ставка за договором, грн"])), own.get().rate)

    # --- Автопарк -------------------------------------------------------------------------------

    def test_fleet_only_own_without_scans(self):
        self.login(ZL)
        wb = self.book("fleet")
        self.assertEqual(wb.sheetnames, ["Тягачі", "Причепи", "Водії", "Водій — тягач", "Причіп — тягач"])
        plates = {r[0] for r in wb["Тягачі"].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(plates, set(Tractor.objects.filter(carrier=self.zl).values_list("plate", flat=True)))
        drivers = list(wb["Водії"].iter_rows(values_only=True))
        header = drivers[0]
        self.assertIn("Телефон", header)
        self.assertFalse(any("скан" in (h or "").lower() for ws in wb for h in next(ws.iter_rows(values_only=True))))
        own = set(Driver.objects.filter(carrier=self.zl).values_list("phone", flat=True))
        self.assertEqual({r[header.index("Телефон")] for r in drivers[1:]}, own)
        self.assertIsInstance(drivers[1][header.index("Посвідчення дійсне до")], datetime.datetime)

        # CSV — один аркуш на вибір
        r = self.get("fleet", format="csv", sheet="drivers")
        self.assertIn("avtopark-drivers", r["Content-Disposition"])
        self.assertEqual(self.get("fleet", format="csv", sheet="nope").status_code, 400)

        self.login(AGRO)  # не перевізник
        self.assertEqual(self.get("fleet").status_code, 403)

    # --- Контрагенти й точки --------------------------------------------------------------------

    def test_counterparties_same_as_screen(self):
        self.login(AGRO)
        api = self.client.get(reverse("api:counterparties")).json()
        header, rows, _ = self.sheet("counterparties")
        self.assertEqual([x["Назва"] for x in rows], [c["title"] for c in api])
        self.assertNotIn("IBAN", " ".join(header))
        _, carriers, _ = self.sheet("counterparties", role="carrier")
        api = self.client.get(reverse("api:counterparties"), {"role": "carrier"}).json()
        self.assertEqual([x["Назва"] for x in carriers], [c["title"] for c in api])
        self.assertTrue(all("перевізник" in x["Ким є для нас"] for x in carriers))
        self.assertEqual(self.get("counterparties", role="boss").status_code, 400)

    def test_points_only_own(self):
        owner = Point.objects.values_list("company_id", flat=True).first()
        m = Membership.objects.filter(company_id=owner, is_active=True).first()
        self.login(m.user)
        _, rows, ws = self.sheet("points")
        self.assertEqual(ws.title, "Точки")
        self.assertEqual({x["Назва"] for x in rows},
                         set(Point.objects.filter(company_id=owner).values_list("name", flat=True)))
        self.assertTrue(all(isinstance(x["Широта"], (int, float)) for x in rows))
        self.login(ZL)  # перевізник точок не має
        _, rows, _ = self.sheet("points")
        self.assertEqual(rows, [])

    def test_anonymous_gets_nothing(self):
        for kind in ("orders", "fleet", "counterparties", "points"):
            self.assertIn(self.get(kind).status_code, (401, 403))
