"""Адаптери зовнішніх сервісів: вибір реалізації, заглушки й точки підключення."""

import io
import os
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from billing import services as billing
from billing.models import TripPayment
from trips import services as trip_services
from trips.models import Trip, TripEvent

from . import bank, edo, insurance, registry, signature, sms
from .base import IntegrationError, NotConnected, setting


class FailingSigner(signature.DocumentSigner):
    name = "failing"

    def sign(self, request):
        raise NotConnected("сервіс недоступний")


class FailingGateway(bank.PaymentGateway):
    name = "failing"

    def reserve(self, trip_ref, amount, payer=None):
        raise IntegrationError("недостатньо коштів")


class RecordingGateway(bank.StubGateway):
    calls = []

    def reserve(self, trip_ref, amount, payer=None):
        RecordingGateway.calls.append((trip_ref, amount))
        return super().reserve(trip_ref, amount, payer)


GETTERS = {
    "SIGNATURE": (signature.get_signer, signature.StubSigner),
    "BANK": (bank.get_gateway, bank.StubGateway),
    "REGISTRY": (registry.get_registry, registry.StubRegistry),
    "EDO": (edo.get_edo, edo.StubEdo),
    "INSURANCE": (insurance.get_insurance, insurance.StubInsurance),
    "SMS": (sms.get_sms, sms.StubSms),
}

# Справжні реалізації та налаштування, без яких вони «не підключені»
REAL = {
    "SIGNATURE": [("diia", ["DIIA_API_URL", "DIIA_ACQUIRER_TOKEN"]),
                  ("idgov", ["IDGOV_CLIENT_ID", "IDGOV_CLIENT_SECRET"])],
    "BANK": [("bank", ["BANK_API_URL", "BANK_API_TOKEN"])],
    "REGISTRY": [("youscore", ["YOUSCORE_API_KEY"]), ("opendatabot", ["OPENDATABOT_API_KEY"])],
    "EDO": [("vchasno", ["VCHASNO_API_TOKEN"]), ("medoc", ["MEDOC_API_TOKEN"])],
    "INSURANCE": [("insurer", ["INSURANCE_API_TOKEN"])],
    "SMS": [("turbosms", ["TURBOSMS_API_TOKEN", "SMS_SENDER_NAME"])],
}


def clean_env():
    """Тести не залежать від того, що лежить у .env розробника."""
    names = [f"INTEGRATION_{s}_BACKEND" for s in GETTERS] + [n for v in REAL.values() for _, ns in v for n in ns]
    return mock.patch.dict(os.environ, {n: "" for n in names})


class BackendSelectionTests(SimpleTestCase):
    def setUp(self):
        patcher = clean_env()
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stub_is_default_for_every_service(self):
        for service, (getter, stub) in GETTERS.items():
            with self.subTest(service=service):
                self.assertIsInstance(getter(), stub)

    def test_short_name_selects_stub_case_insensitive(self):
        with override_settings(INTEGRATION_SIGNATURE_BACKEND=" Stub "):
            self.assertIsInstance(signature.get_signer(), signature.StubSigner)

    def test_dotted_path_selects_custom_class(self):
        with override_settings(INTEGRATION_SIGNATURE_BACKEND="integrations.tests.FailingSigner"):
            self.assertIsInstance(signature.get_signer(), FailingSigner)

    def test_unknown_name_is_configuration_error(self):
        with override_settings(INTEGRATION_BANK_BACKEND="privat"):
            with self.assertRaisesMessage(ImproperlyConfigured, "INTEGRATION_BANK_BACKEND"):
                bank.get_gateway()

    def test_environment_variable_used_when_not_in_settings(self):
        with mock.patch.dict(os.environ, {"INTEGRATION_SMS_BACKEND": "integrations.sms.StubSms"}):
            self.assertIsInstance(sms.get_sms(), sms.StubSms)
            self.assertEqual(setting("INTEGRATION_SMS_BACKEND"), "integrations.sms.StubSms")

    def test_settings_win_over_environment(self):
        with mock.patch.dict(os.environ, {"INTEGRATION_BANK_BACKEND": "bank"}), \
                override_settings(INTEGRATION_BANK_BACKEND="stub"):
            self.assertIsInstance(bank.get_gateway(), bank.StubGateway)

    def test_real_backends_without_keys_are_not_connected(self):
        for service, variants in REAL.items():
            getter = GETTERS[service][0]
            for name, _keys in variants:
                with self.subTest(service=service, backend=name), \
                        override_settings(**{f"INTEGRATION_{service}_BACKEND": name}):
                    with self.assertRaises(NotConnected):
                        getter()

    def test_real_backends_with_keys_still_refuse_until_implemented(self):
        # YouScore уже реалізовано (див. test_registry.py); Opendatabot — ще ні.
        with override_settings(INTEGRATION_REGISTRY_BACKEND="opendatabot", OPENDATABOT_API_KEY="test-not-a-key"):
            r = registry.get_registry()
            self.assertIsInstance(r, registry.OpendatabotRegistry)
            with self.assertRaises(NotConnected):
                r.lookup("12345678")


class StubTests(SimpleTestCase):
    def test_signature_stub_returns_time(self):
        res = signature.StubSigner().sign(signature.SignatureRequest("ttn", "1/01", "driver"))
        self.assertEqual(res.provider, "stub")
        self.assertIsNotNone(res.signed_at)
        self.assertTrue(signature.StubSigner().verify(""))

    def test_bank_stub_always_reserves(self):
        res = bank.StubGateway().reserve("1/01", Decimal("1000.00"))
        self.assertEqual((res.provider, res.reference), ("stub", ""))

    def test_registry_stub_never_invents_data(self):
        res = registry.StubRegistry().lookup("12345678")
        self.assertEqual(res.status, registry.NOT_CONNECTED)
        self.assertIsNone(res.company)
        self.assertIn("вручну", res.message)
        risks = registry.StubRegistry().check_risks("1234567890")
        self.assertEqual(risks.status, registry.NOT_CONNECTED)
        self.assertIsNone(risks.sanctions)

    def test_registry_checks_code_format(self):
        for bad in ["", "123", "1234567", "123456789", "abcdefgh"]:
            with self.subTest(code=bad), self.assertRaises(IntegrationError):
                registry.StubRegistry().lookup(bad)

    @clean_env()
    def test_lookup_company_turns_missing_keys_into_not_connected(self):
        with override_settings(INTEGRATION_REGISTRY_BACKEND="opendatabot"):
            res = registry.lookup_company(" 12345678 ")
        self.assertEqual(res.status, registry.NOT_CONNECTED)
        self.assertIn("OPENDATABOT_API_KEY", res.message)

    def test_other_stubs(self):
        self.assertEqual(edo.StubEdo().send(edo.EdoDocument("ttn", "1/01", {}), "1", "2").status, "local")
        self.assertFalse(insurance.StubInsurance().insure_trip("1/01", "пшениця", Decimal("1")).insured)
        self.assertFalse(sms.StubSms().send("+380000000000", "код").sent)


@override_settings(PLATFORM_FEE_PER_T="10")
class ConnectionPointTests(TestCase):
    """Точки підключення: поведінка з заглушкою не змінилася, відмова сервісу нічого не записує."""

    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_trips", stdout=io.StringIO())

    def setUp(self):
        patcher = clean_env()
        patcher.start()
        self.addCleanup(patcher.stop)
        self.trip = Trip.objects.select_related("allocation__order").get(allocation__order__number=1042, seq=9)

    def in_transit(self):
        Trip.objects.filter(pk=self.trip.pk).update(
            status=Trip.Status.IN_TRANSIT, signed_shipper_at=None, signed_driver_at=None,
            signed_consignee_at=None)
        return Trip.objects.get(pk=self.trip.pk)

    def test_sign_ttn_with_stub(self):
        trip = trip_services.sign_ttn(self.in_transit(), "driver")
        self.assertIsNotNone(trip.signed_driver_at)
        self.assertTrue(TripEvent.objects.filter(trip=trip, note="Е-ТТН підписав водій").exists())

    @override_settings(INTEGRATION_SIGNATURE_BACKEND="integrations.tests.FailingSigner")
    def test_sign_ttn_failure_saves_nothing(self):
        trip = self.in_transit()
        events = TripEvent.objects.filter(trip=trip).count()
        with self.assertRaisesMessage(ValidationError, "сервіс недоступний"):
            trip_services.sign_ttn(trip, "shipper")
        trip.refresh_from_db()
        self.assertIsNone(trip.signed_shipper_at)
        self.assertEqual(TripEvent.objects.filter(trip=trip).count(), events)

    @override_settings(INTEGRATION_SIGNATURE_BACKEND="integrations.tests.FailingSigner")
    def test_sign_ttn_checks_rules_before_calling_service(self):
        trip = self.in_transit()
        with self.assertRaisesMessage(ValidationError, "Одержувач підписує після приймання"):
            trip_services.sign_ttn(trip, "consignee")

    @override_settings(INTEGRATION_BANK_BACKEND="integrations.tests.RecordingGateway")
    def test_reserve_passes_amount_to_bank(self):
        RecordingGateway.calls = []
        payment = billing.reserve(self.trip)
        self.assertEqual(RecordingGateway.calls, [(Trip.objects.get(allocation__order__number=1042, seq=9).ttn_number, payment.reserved_amount)])
        self.assertEqual(payment.reserved_amount, billing.amounts(self.trip)["total"])

    @override_settings(INTEGRATION_BANK_BACKEND="integrations.tests.FailingGateway")
    def test_reserve_failure_creates_no_payment(self):
        with self.assertRaisesMessage(ValidationError, "недостатньо коштів"):
            billing.reserve(self.trip)
        self.assertFalse(TripPayment.objects.filter(trip=self.trip).exists())
