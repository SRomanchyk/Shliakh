"""Документи ТЗ: автоматичні перевірки, нагадування про строки, скарги, рішення оператора, видимість."""

import datetime
import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from companies.models import Membership
from notifications.models import Notification, OperatorAlert
from trips.models import Trip

from . import doc_checks
from .models import Decision, DocReminder, FleetComplaint, FleetFlag, Tractor, Trailer
from .tests import carrier, driver, tractor, trailer

D = datetime.date
C = FleetFlag.Code
TODAY = D(2027, 3, 1)
TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-fleetdocs-")
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def codes(obj):
    return set(doc_checks.open_flags(obj).values_list("code", flat=True))


class VinTests(TestCase):
    def test_format_and_check_digit(self):
        self.assertTrue(doc_checks.vin_format_ok("1M8GDM9AXKP042788"))
        self.assertTrue(doc_checks.vin_check_digit_ok("1M8GDM9AXKP042788"))  # приклад із ISO 3779
        self.assertFalse(doc_checks.vin_check_digit_ok("1M8GDM9A1KP042788"))
        self.assertFalse(doc_checks.vin_format_ok("1M8GDM9AXKP04278O"))  # O заборонена
        self.assertFalse(doc_checks.vin_format_ok("1M8GDM9AXKP04278"))   # 16 символів


class AutoCheckTests(TestCase):
    def setUp(self):
        self.a = carrier("99990001", "Перевізник А")
        self.b = carrier("99990002", "Перевізник Б")

    def test_duplicate_reg_cert_across_carriers_flags_both(self):
        t1 = tractor(self.a, plate="AA0001AA", vin="1M8GDM9AXKP042788")
        t2 = tractor(self.b, plate="AA0002AA", vin="1M8GDM9AXKP042789")  # той самий «САА 1» з хелпера
        self.assertIn(C.DUP_REG_CERT, codes(t1))
        self.assertIn(C.DUP_REG_CERT, codes(t2))
        flag = doc_checks.open_flags(t2).get(code=C.DUP_REG_CERT)
        self.assertIn("Перевізник А", flag.text)            # оператор бачить, у кого
        self.assertNotIn("Перевізник А", flag.carrier_text)  # перевізник — ні
        self.assertEqual(flag.level, FleetFlag.Level.PROBLEM)
        # перевізник виправив номер — позначка знімається сама
        t2.reg_cert_number = "САА 999"
        t2.save()
        self.assertNotIn(C.DUP_REG_CERT, codes(t2))
        self.assertTrue(FleetFlag.objects.filter(tractor=t2, code=C.DUP_REG_CERT, resolved_at__isnull=False).exists())

    def test_plate_shared_between_tractor_and_trailer_and_vin(self):
        tractor(self.a, plate="AA0003AA", vin="1M8GDM9AXKP042788")
        tr = trailer(self.b, plate="AA 0003 АА")
        tr.vin = "1M8GDM9AXKP042788"
        tr.reg_cert_number = "СХЕ 1"
        tr.save()
        self.assertTrue({C.DUP_PLATE, C.DUP_VIN} <= codes(tr))

    def test_vin_check_digit_is_only_info(self):
        t = tractor(self.a, plate="AA0004AA", vin="WMA06XZZ7KM100021")
        flag = doc_checks.open_flags(t).get(code=C.VIN_CHECK_DIGIT)
        self.assertEqual(flag.level, FleetFlag.Level.INFO)
        self.assertNotEqual(doc_checks.public_status(t)["status"], "remarks")

    def test_trailer_factory_number_not_checked_as_vin(self):
        tr = trailer(self.a)
        tr.vin = "ZN-4471"
        tr.save()
        self.assertFalse(codes(tr) & {C.VIN_FORMAT, C.VIN_CHECK_DIGIT})
        tr.vin = "1M8GDM9AXKP04278I"
        tr.save()
        self.assertIn(C.VIN_FORMAT, codes(tr))

    def test_ownership_terms(self):
        t = Tractor(carrier=self.a, make_model="DAF", plate="AA0005AA", vin="1M8GDM9AXKP042788",
                    reg_cert_number="СХЕ 5", ownership="leasing", ownership_doc="Договір № 1")
        t.save()
        self.assertIn(C.OWNERSHIP_NO_DATE, codes(t))
        t.ownership_valid_to = timezone.localdate() + datetime.timedelta(days=10)
        t.save()
        self.assertEqual(codes(t), {C.OWNERSHIP_EXPIRING})
        doc_checks.check_object(t, today=t.ownership_valid_to + datetime.timedelta(days=1))
        self.assertEqual(codes(t), {C.OWNERSHIP_EXPIRED})
        self.assertEqual(doc_checks.public_status(t)["status"], "remarks")

    def test_driver_license_and_medical(self):
        dr = driver(self.a, valid=timezone.localdate() + datetime.timedelta(days=5))
        self.assertIn(C.LICENSE_EXPIRING, codes(dr))
        dr.medical_valid_to = timezone.localdate() - datetime.timedelta(days=1)
        dr.save()
        self.assertIn(C.MEDICAL_EXPIRED, codes(dr))

    def test_inactive_record_flags_resolved(self):
        dr = driver(self.a, valid=timezone.localdate() + datetime.timedelta(days=5))
        dr.is_active = False
        dr.save()
        self.assertEqual(codes(dr), set())

    def test_rejected_flag_not_recreated(self):
        t = Tractor(carrier=self.a, make_model="DAF", plate="AA0006AA", vin="1M8GDM9AXKP042788",
                    reg_cert_number="СХЕ 6", ownership="rent", ownership_doc="Договір № 2")
        t.save()
        flag = doc_checks.open_flags(t).get(code=C.OWNERSHIP_NO_DATE)
        op = get_user_model().objects.create_user(email="op@x.example", password="x", is_staff=True)
        with self.assertRaises(ValidationError):  # «відхилено» — лише з коментарем
            doc_checks.decide_flag(flag, Decision.REJECTED, "", op)
        doc_checks.decide_flag(flag, Decision.REJECTED, "Безстрокова оренда, договір бачив", op)
        doc_checks.run_all()
        self.assertEqual(doc_checks.open_flags(t).filter(code=C.OWNERSHIP_NO_DATE).count(), 1)
        self.assertEqual(doc_checks.open_flags(t).get(code=C.OWNERSHIP_NO_DATE).decision, Decision.REJECTED)

    def test_verification_resets_when_document_changes(self):
        t = tractor(self.a, plate="AA0007AA", vin="1M8GDM9AXKP042788")
        op = get_user_model().objects.create_user(email="op2@x.example", password="x", is_staff=True)
        doc_checks.verify_docs(t, op)
        self.assertEqual(doc_checks.public_status(t)["status"], "checked")
        t.make_model = "MAN TGX 18.500"  # не документ
        t.save()
        t.refresh_from_db()
        self.assertIsNotNone(t.docs_verified_at)
        t.reg_cert_number = "САА 77"
        t.save()
        t.refresh_from_db()
        self.assertIsNone(t.docs_verified_at)

    def test_ai_stub_makes_no_marks(self):
        from integrations.scan_ai import get_scan_checker
        t = tractor(self.a, plate="AA0008AA", vin="1M8GDM9AXKP042788")
        result = get_scan_checker().check_scan(None, "reg_cert", {})
        self.assertFalse(result.checked)
        self.assertEqual(doc_checks.check_scans_ai(t, ["reg_cert_scan"]), [])


class ReminderTests(TestCase):
    def setUp(self):
        self.a = carrier("99990003", "Перевізник В")
        user = get_user_model().objects.create_user(email="fleet@v.example", password="x")
        Membership.objects.create(user=user, company=self.a, position=Membership.Position.DIRECTOR)
        self.t = Tractor(carrier=self.a, make_model="DAF", plate="AA0010AA", vin="1M8GDM9AXKP042788",
                         reg_cert_number="СХЕ 10", ownership="leasing", ownership_doc="Договір № 3",
                         ownership_valid_to=TODAY + datetime.timedelta(days=30))
        self.t.save()

    def sent(self):
        return Notification.objects.filter(company=self.a, kind=Notification.Kind.FLEET_DOCS).count()

    def test_30_7_and_expired_once_each(self):
        doc_checks.send_expiry_reminders(TODAY - datetime.timedelta(days=1))  # 31 день — ще рано
        self.assertEqual(self.sent(), 0)
        doc_checks.send_expiry_reminders(TODAY)
        doc_checks.send_expiry_reminders(TODAY)  # повторний запуск того самого дня — без дубля
        self.assertEqual(self.sent(), 1)
        doc_checks.send_expiry_reminders(TODAY + datetime.timedelta(days=10))
        self.assertEqual(self.sent(), 1)
        doc_checks.send_expiry_reminders(TODAY + datetime.timedelta(days=23))  # 7 днів
        self.assertEqual(self.sent(), 2)
        doc_checks.send_expiry_reminders(TODAY + datetime.timedelta(days=31))  # сплив
        self.assertEqual(self.sent(), 3)
        self.assertIn("сплив", Notification.objects.filter(company=self.a).first().text)

    def test_missed_threshold_sends_nearest_only(self):
        doc_checks.send_expiry_reminders(TODAY + datetime.timedelta(days=25))  # 5 днів, 30-денне пропущено
        self.assertEqual(self.sent(), 1)
        self.assertEqual(set(DocReminder.objects.values_list("days", flat=True)), {7, 30})

    def test_renewed_document_gets_new_reminders(self):
        doc_checks.send_expiry_reminders(TODAY)
        self.t.ownership_valid_to = TODAY + datetime.timedelta(days=400)
        self.t.save()
        doc_checks.send_expiry_reminders(TODAY + datetime.timedelta(days=370))
        self.assertEqual(self.sent(), 2)

    def test_command_and_task(self):
        out = io.StringIO()
        call_command("check_fleet_docs", day=TODAY.isoformat(), stdout=out)
        self.assertIn("нагадувань перевізникам 1", out.getvalue())
        from .tasks import daily_doc_checks
        self.assertEqual(daily_doc_checks.apply().get()["reminders"], 0)  # eager без Redis; уже надіслано


@override_settings(MEDIA_ROOT=TMP_MEDIA, OPERATOR_EMAILS=["operator@platform.example"])
class ComplaintTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())
        cls.trip = Trip.objects.get(allocation__order__number=1042, seq=10)
        o = cls.trip.order
        cls.customer, cls.shipper, cls.consignee = o.customer, o.shipper, o.consignee
        cls.carrier = cls.trip.allocation.carrier

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def login(self, company):
        user = Membership.objects.filter(company=company, is_active=True).first().user
        self.client.force_login(user)
        return user

    def complain(self, **data):
        body = {"subject": "tractor", "reason": "plate", "note": "На машині інший номер"}
        body.update(data)
        return self.client.post(reverse("api:trip-fleet-complaint", args=[self.trip.id]), body)

    def test_shipper_complains_carrier_sees_without_author(self):
        self.login(self.shipper)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            r = self.complain(photo=SimpleUploadedFile("p.png", PNG, content_type="image/png"))
        self.assertEqual(r.status_code, 201, r.content)
        c = FleetComplaint.objects.get()
        self.assertEqual((c.role, c.company, c.tractor), ("shipper", self.shipper, self.trip.tractor))
        self.assertTrue(OperatorAlert.objects.filter(kind="fleet_complaint").exists())
        self.assertTrue(any("operator@platform.example" in m.to for m in mail.outbox))
        # повторна скарга тієї ж компанії на той самий тягач — ні
        self.assertEqual(self.complain().status_code, 400)
        # перевізник: суть є, автора немає — ні в API, ні в сповіщенні
        self.login(self.carrier)
        data = self.client.get(reverse("api:fleet-docs")).json()
        item = data["complaints"][0]
        self.assertIsNone(item["author"])
        self.assertTrue(item["can_reply"])
        self.assertNotIn(str(self.shipper), str(data))
        note = Notification.objects.filter(company=self.carrier, kind=Notification.Kind.FLEET_DOCS).first()
        self.assertNotIn(str(self.shipper), note.text)
        self.assertEqual(self.client.get(reverse("api:fleet-complaint-photo", args=[c.id])).status_code, 200)
        r = self.client.post(reverse("api:fleet-complaint-reply", args=[c.id]), {"text": "Номер переоформили, скан додано"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(FleetComplaint.objects.get().state, "answered")
        # одержувач (ще не завантажено — рейсу не бачить) і чужий — фото не отримують
        self.login(self.consignee)
        self.assertEqual(self.client.get(reverse("api:fleet-complaint-photo", args=[c.id])).status_code, 404)

    def test_photo_metadata_removed(self):
        """Фото скарги зберігається без EXIF (модель телефона, GPS могли б видати автора перевізнику)."""
        from PIL import Image

        exif = Image.Exif()
        exif[0x010F] = "PhoneMaker"  # Make
        exif[0x0110] = "PhoneModel X"  # Model
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(buf, format="JPEG", exif=exif)
        self.assertIn(b"PhoneModel X", buf.getvalue())
        self.login(self.shipper)
        r = self.complain(photo=SimpleUploadedFile("p.jpg", buf.getvalue(), content_type="image/jpeg"))
        self.assertEqual(r.status_code, 201, r.content)
        c = FleetComplaint.objects.get()
        with c.photo.open("rb") as f:
            stored = f.read()
        self.assertNotIn(b"PhoneModel X", stored)
        with Image.open(io.BytesIO(stored)) as img:
            self.assertEqual((img.format, img.size, len(img.getexif())), ("JPEG", (8, 8), 0))

    def test_carrier_cannot_complain_and_other_reason_needs_text(self):
        self.login(self.carrier)
        self.assertEqual(self.complain().status_code, 403)
        self.login(self.customer)
        self.assertEqual(self.complain(reason="other", note="").status_code, 400)
        self.assertEqual(self.complain(subject="driver", reason="license").status_code, 201)

    def test_daily_limit(self):
        self.login(self.customer)
        with self.settings(FLEET_COMPLAINTS_PER_DAY=1):
            self.assertEqual(self.complain().status_code, 201)
            self.assertEqual(self.complain(subject="trailer", reason="expired").status_code, 400)

    def test_trip_card_shows_result_not_scans(self):
        self.login(self.customer)
        data = self.client.get(reverse("api:trip-fleet-docs", args=[self.trip.id])).json()
        self.assertTrue(data["can_complain"])
        self.assertEqual({s["subject"] for s in data["subjects"]}, {"tractor", "trailer", "driver"})
        self.assertNotIn("scan", str(data))
        # і в картці рейсу немає посилань на скани ТЗ
        self.assertNotIn("reg_cert_scan", self.client.get(reverse("api:trip-detail", args=[self.trip.id])).content.decode())

    def test_operator_decision_block_stops_new_trips(self):
        self.login(self.customer)
        self.complain()
        c = FleetComplaint.objects.get()
        op = get_user_model().objects.create_user(email="op3@x.example", password="x", is_staff=True)
        with self.assertRaises(ValidationError):
            doc_checks.decide_complaint(c, Decision.BLOCKED, "", op)
        doc_checks.decide_complaint(c, Decision.BLOCKED, "Номер на машині не збігається зі свідоцтвом", op)
        t = Tractor.objects.get(pk=self.trip.tractor_id)
        self.assertIsNotNone(t.blocked_at)
        self.assertEqual(doc_checks.public_status(t)["status"], "blocked")
        self.assertTrue(Notification.objects.filter(company=self.customer, text__contains="розглянув").exists())
        # уже призначений рейс не ламається (довозить), а нове призначення цього тягача — ні
        trip = Trip.objects.get(pk=self.trip.pk)
        trip.full_clean()
        new = Trip(allocation=trip.allocation, tractor=t, date=trip.date)
        with self.assertRaises(ValidationError) as e:
            new.full_clean()
        self.assertIn("заблоковано оператором", str(e.exception))
        doc_checks.unblock(t, op)
        t.refresh_from_db()
        self.assertIsNone(t.blocked_at)

    def test_confirmed_complaint_shows_remarks_until_reverified(self):
        self.login(self.customer)
        self.complain()
        op = get_user_model().objects.create_user(email="op4@x.example", password="x", is_staff=True)
        doc_checks.decide_complaint(FleetComplaint.objects.get(), Decision.CONFIRMED, "", op)
        t = Tractor.objects.get(pk=self.trip.tractor_id)
        self.assertEqual(doc_checks.public_status(t)["status"], "remarks")
        doc_checks.verify_docs(t, op)
        self.assertEqual(doc_checks.public_status(t)["status"], "checked")


class AdminQueueTests(TestCase):
    def test_queue_page_and_flag_decision_in_admin(self):
        a = carrier("99990005", "Перевізник Г")
        t = Tractor(carrier=a, make_model="DAF", plate="AA0020AA", vin="1M8GDM9AXKP042788",
                    reg_cert_number="СХЕ 20", ownership="rent", ownership_doc="Договір № 4")
        t.save()
        op = get_user_model().objects.create_superuser(email="root@x.example", password="x")
        self.client.force_login(op)
        r = self.client.get(reverse("admin:fleet_attentionqueue_changelist"))
        self.assertContains(r, "AA0020AA")
        self.assertContains(r, "Не перевірено ШІ")
        flag = doc_checks.open_flags(t).get()
        r = self.client.post(reverse("admin:fleet_fleetflag_change", args=[flag.pk]),
                             {"decision": "blocked", "decision_note": "Договору оренди немає"})
        self.assertEqual(r.status_code, 302)
        t.refresh_from_db()
        self.assertIsNotNone(t.blocked_at)
        for name in ("fleet_tractor", "fleet_fleetcomplaint", "fleet_fleetflag", "notifications_operatoralert"):
            self.assertEqual(self.client.get(reverse(f"admin:{name}_changelist")).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("admin:fleet_tractor_change", args=[t.pk])).status_code, 200)
        r = self.client.post(reverse("admin:fleet_tractor_changelist"),
                             {"action": "action_unblock", "_selected_action": [t.pk]})
        self.assertEqual(r.status_code, 302)
        t.refresh_from_db()
        self.assertIsNone(t.blocked_at)


class DemoTests(TestCase):
    def test_demo_has_expiring_ownership_flag(self):
        call_command("load_demo_fleet", stdout=io.StringIO())
        t = Tractor.objects.get(vin="YS2R4X20005100052")
        self.assertIn(C.OWNERSHIP_EXPIRING, codes(t))
        # хвиля 2: демо — «не перевірено», крім показового причепа (fleet/test_transfer.py)
        self.assertEqual(Trailer.objects.filter(docs_verified_at__isnull=False).count(), 1)
