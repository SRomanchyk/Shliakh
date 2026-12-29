"""Продаж машини (рішення 29.12.2026, хвиля 2): зрозуміле повідомлення про зайнятий номер, архівування й передача
оператором, автоперевірка дублів після архівування, демо — «не перевірено»."""

import datetime
import io

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from companies.models import Membership
from notifications.models import Notification

from . import doc_checks, transfer
from .models import Driver, DriverAssignment, FleetFlag, Tractor, Trailer
from .tests import assign, carrier, driver, tractor, trailer

C = FleetFlag.Code
VIN = "1M8GDM9AXKP042788"


def codes(obj):
    return set(doc_checks.open_flags(obj).values_list("code", flat=True))


class TakenNumberTests(TestCase):
    def setUp(self):
        self.a = carrier("99990011", "Старий Власник")
        self.b = carrier("99990012", "Новий Власник")
        self.t = tractor(self.a, plate="ВН 1000 АА", vin=VIN)

    def test_foreign_plate_and_vin_message_without_other_carrier(self):
        new = Tractor(carrier=self.b, make_model="MAN", plate="BH1000AA", vin=VIN, reg_cert_number="САА 9")
        with self.assertRaises(ValidationError) as e:
            new.full_clean()
        errors = e.exception.message_dict
        for field in ("plate", "vin"):
            self.assertEqual(len(errors[field]), 1, errors)  # одне зрозуміле повідомлення, без дубля від Django
            self.assertIn("уже зареєстровано на іншого перевізника", errors[field][0])
            self.assertIn("зверніться до оператора", errors[field][0])
            self.assertNotIn("Старий Власник", errors[field][0])

    def test_own_duplicate_message(self):
        with self.assertRaises(ValidationError) as e:
            tractor(self.a, plate="ВН 1000 АА", vin="WMA06XZZ7KM000009")
        self.assertIn("У вашому автопарку вже є тягач", e.exception.message_dict["plate"][0])

    def test_inactive_record_still_holds_number(self):
        self.t.is_active = False
        self.t.save()
        with self.assertRaises(ValidationError):
            tractor(self.b, plate="ВН 1000 АА", vin=VIN)

    def test_api_create_shows_message(self):
        user = get_user_model().objects.create_user(email="fleet@b.example", password="x")
        Membership.objects.create(user=user, company=self.b, position=Membership.Position.DIRECTOR, is_admin=True)
        self.client.force_login(user)
        r = self.client.post(reverse("api:tractors-create"),
                             {"make_model": "MAN", "plate": "ВН 1000 АА", "vin": VIN, "reg_cert_number": "САА 9"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)
        body = r.content.decode()
        self.assertIn("іншого перевізника", body)
        self.assertNotIn("Старий Власник", body)


class ArchiveTests(TestCase):
    def setUp(self):
        self.a = carrier("99990021", "Продавець")
        self.b = carrier("99990022", "Покупець")
        self.op = get_user_model().objects.create_superuser(email="root@op.example", password="x")
        for company in (self.a, self.b):
            user = get_user_model().objects.create_user(email=f"boss@{company.code}.example", password="x")
            Membership.objects.create(user=user, company=company, position=Membership.Position.DIRECTOR, is_admin=True)
        self.t = tractor(self.a, plate="АА 2000 ВВ", vin=VIN)
        self.dr = driver(self.a)
        assign(self.t, self.dr, timezone.localdate() - datetime.timedelta(days=10))

    def test_archive_frees_plate_and_vin_and_keeps_history(self):
        with self.assertRaises(ValidationError):
            transfer.archive(self.t, "", self.op)  # без причини — ні
        transfer.archive(self.t, "Продано, договір № 5", self.op)
        self.t.refresh_from_db()
        self.assertFalse(self.t.is_active)
        self.assertIsNotNone(self.t.archived_at)
        link = DriverAssignment.objects.get(tractor=self.t)
        self.assertEqual(link.date_to, timezone.localdate())  # прив'язку закрито сьогодні, не видалено
        # новий власник вносить машину сам
        new = tractor(self.b, plate="АА2000ВВ", vin=VIN)
        self.assertNotIn(C.DUP_VIN, codes(new))
        self.assertNotIn(C.DUP_PLATE, codes(new))
        self.assertNotIn(C.DUP_REG_CERT, codes(new))
        # старий запис не повернути в роботу
        self.t.is_active = True
        with self.assertRaises(ValidationError) as e:
            self.t.full_clean()
        self.assertIn("архівовано", str(e.exception))
        with self.assertRaises(ValidationError):
            transfer.archive(self.t, "Ще раз", self.op)
        self.assertTrue(Notification.objects.filter(company=self.a, text__contains="архівовано оператором").exists())

    def test_transfer_creates_record_for_new_owner(self):
        new = transfer.archive(self.t, "Продано ТОВ «Покупець»", self.op, new_carrier=self.b)
        self.t.refresh_from_db()
        self.assertEqual(self.t.transferred_to, new)
        self.assertEqual((new.carrier, new.plate, new.vin, new.is_active), (self.b, self.t.plate, VIN, True))
        self.assertIsNone(new.docs_verified_at)
        self.assertFalse(new.reg_cert_scan)
        text = Notification.objects.filter(company=self.b).latest("id").text
        self.assertIn("переданий від попереднього власника", text)
        self.assertNotIn("Продавець", text)
        with self.assertRaises(ValidationError):
            transfer.archive(new, "Назад тому самому", self.op, new_carrier=self.b)

    def test_duplicate_check_still_catches_simultaneous_records(self):
        """Причіп: держномер унікальний, але свідоцтво й заводський номер — ні; дубль у двох живих записах
        лишається позначкою, а після архівування старого запису зникає."""
        old = trailer(self.a, plate="АА 3000 ХО")
        new = trailer(self.b, plate="АА 3001 ХО")  # те саме свідоцтво «САА 2» з хелпера
        self.assertIn(C.DUP_REG_CERT, codes(new))
        transfer.archive(old, "Продано", self.op)
        self.assertNotIn(C.DUP_REG_CERT, codes(new))
        self.assertEqual(codes(old), set())

    def test_busy_trip_blocks_archive(self):
        call_command("load_demo_trips", stdout=io.StringIO())
        busy = transfer.busy_trips(Tractor.objects.get(plate="BH2731EK")).first()
        self.assertIsNotNone(busy)
        with self.assertRaises(ValidationError) as e:
            transfer.archive(busy.tractor, "Продано", self.op)
        self.assertIn(busy.ttn_number, str(e.exception))

    def test_admin_archive_and_transfer(self):
        self.client.force_login(self.op)
        url = reverse("admin:fleet_tractor_change", args=[self.t.pk])
        page = self.client.get(url)
        self.assertContains(page, "Передати новому власнику")
        data = {
            "carrier": self.a.pk, "make_model": self.t.make_model, "plate": self.t.plate, "vin": self.t.vin,
            "year": "", "is_active": "on", "reg_cert_number": self.t.reg_cert_number, "ownership": "own",
            "ownership_doc": "", "ownership_valid_to": "", "blocked_reason": "", "operator_action": "transfer",
            "archive_reason": "", "transfer_to": self.b.pk,
        }
        for ias in page.context["inline_admin_formsets"]:  # керівні поля й наявні рядки вкладених таблиць
            fs = ias.formset
            for name in fs.management_form.fields:
                data[fs.management_form.add_prefix(name)] = fs.management_form[name].value()
            for form in fs.initial_forms:
                for name in form.fields:
                    if form[name].value() is not None:
                        data[form.add_prefix(name)] = form[name].value()
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 200)  # без причини — помилка форми
        self.assertContains(r, "Вкажіть причину")
        data["archive_reason"] = "Продано за договором № 7"
        r = self.client.post(url, data)
        ctx = r.context or {}
        self.assertEqual(r.status_code, 302, (ctx.get("errors"), [f.errors for f in ctx.get("inline_admin_formsets", [])
                                                                   for f in [f.formset]]))
        self.t.refresh_from_db()
        self.assertIsNotNone(self.t.archived_at)
        self.assertEqual(self.t.transferred_to.carrier, self.b)
        self.assertContains(self.client.get(url), "передано в")
        r = self.client.get(reverse("admin:fleet_tractor_changelist"), {"archived_at__isempty": "0"})
        self.assertEqual(r.status_code, 200)


class DemoNotCheckedTests(TestCase):
    def test_demo_mostly_not_checked(self):
        call_command("load_demo_fleet", stdout=io.StringIO())
        verified = {*Tractor.objects.filter(docs_verified_at__isnull=False).values_list("plate", flat=True),
                    *Trailer.objects.filter(docs_verified_at__isnull=False).values_list("plate", flat=True)}
        self.assertEqual(verified, {"BH2731EK", "BH4417XO"})
        self.assertEqual(list(Driver.objects.filter(docs_verified_at__isnull=False).values_list("last_name", flat=True)),
                         ["Мартинюк"])
        t = Tractor.objects.get(plate="BH6604EM")
        self.assertEqual(doc_checks.public_status(t)["status"], "not_checked")
        # повторний запуск теж не «перевіряє» решту
        call_command("load_demo_fleet", stdout=io.StringIO())
        self.assertEqual(Tractor.objects.filter(docs_verified_at__isnull=False).count(), 1)
