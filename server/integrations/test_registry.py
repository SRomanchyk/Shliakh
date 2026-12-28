"""YouScore: розбір відповідей і помилки HTTP — без справжніх запитів (urlopen підмінено).

Приклади відповідей складено з прикладів у специфікації YouScore
(https://api.youscore.com.ua/swagger/v1/swagger.json): /v1/usr/{code} і /v1/expressAnalysis/{code}.
"""

import io
import json
import os
import socket
import urllib.error
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from . import registry
from .base import IntegrationError, NotConnected

USR_EXAMPLE = {
    "name": {
        "fullName": "ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ \"Ю-КОНТРОЛ\"",
        "shortName": "ТОВ \"Ю-КОНТРОЛ\"",
    },
    "code": "36192037",
    "legalPersonName": "\"Ю-КОНТРОЛ\"",
    "legalForm": "ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ",
    "status": "Не перебуває в процесі припинення",
    "address": "Україна, 02098, місто Київ, ВУЛИЦЯ ШУМСЬКОГО ЮРІЯ, будинок 1А, офіс 117",
    "addressParts": {"zip": "02098", "city": "Київ", "building": "1А", "apartment": "117", "apartmentType": "офіс"},
    "mainEconomicActivity": {"code": "58.29", "description": "Видання іншого програмного забезпечення"},
    "economicActivities": [{"isMain": True, "code": "58.29", "description": "Видання іншого програмного забезпечення"}],
    "signers": [
        {"name": "ГЛОБА ДАНИЛО МАРКОВИЧ", "role": "підписант"},
        {"name": "МІЛЬМАН СЕРГІЙ АРКАДІЙОВИЧ", "role": "керівник"},
    ],
    "contractorType": "Юридична особа (ЮО)",
}

EXPRESS_EXAMPLE = {
    "code": "36192037",
    "url": "https://youscore.com.ua/company/36192037",
    "features": [
        {"featureId": 25, "featureName": "Санкції, пов'язані із cуб'єктом господарювання", "group": "Санкції",
         "groupId": 10, "caution": "max", "value": "Є санкції, пов'язані із cуб'єктом господарювання",
         "valueCode": 2, "data": None},
        {"featureId": 7, "featureName": "Податковий борг", "group": "Податки", "caution": "average",
         "value": "Є податковий борг", "valueCode": 1},
        {"featureId": 3, "featureName": "Стан", "group": "Реєстрація", "caution": "min", "value": "Зареєстровано",
         "valueCode": 0},
    ],
}


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._body = b"" if payload is None else (
            payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8"))

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code):
    return urllib.error.HTTPError("https://api.youscore.com.ua/x", code, "err", {}, io.BytesIO(b""))


@override_settings(INTEGRATION_REGISTRY_BACKEND="youscore", YOUSCORE_API_KEY="test-not-a-key")
class YouScoreTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"YOUSCORE_API_URL": "", "YOUSCORE_TIMEOUT": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        cache.clear()

    def urlopen(self, *results):
        return mock.patch("integrations.registry.urllib.request.urlopen", side_effect=list(results))

    def test_lookup_parses_documented_example(self):
        with self.urlopen(FakeResponse(200, USR_EXAMPLE)) as opened:
            res = registry.YouScoreRegistry().lookup("36192037")
        self.assertEqual(res.status, registry.FOUND)
        c = res.company
        self.assertEqual(c.name, "Ю-КОНТРОЛ")
        self.assertEqual(c.short_name, "ТОВ \"Ю-КОНТРОЛ\"")
        self.assertEqual(c.legal_form_code, "ТОВ")
        self.assertIn("ШУМСЬКОГО", c.address)
        self.assertEqual(c.director, "МІЛЬМАН СЕРГІЙ АРКАДІЙОВИЧ")
        self.assertEqual(c.state_code, registry.STATE_REGISTERED)
        self.assertEqual((c.kved, c.kved_name), ("58.29", "Видання іншого програмного забезпечення"))
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.youscore.com.ua/v1/usr/36192037")
        self.assertEqual(request.get_header("Authorization"), "bearer test-not-a-key")
        self.assertNotIn("test-not-a-key", request.full_url)  # ключ не в адресі
        self.assertEqual(opened.call_args.kwargs["timeout"], 10.0)

    def test_address_from_parts_and_main_activity_from_list(self):
        data = {k: v for k, v in USR_EXAMPLE.items() if k not in ("address", "mainEconomicActivity", "legalPersonName")}
        c = registry.YouScoreRegistry.parse_usr("36192037", data)
        self.assertEqual(c.address, "02098, Київ, буд. 1А, офіс 117")
        self.assertEqual(c.kved, "58.29")
        self.assertEqual(c.name, "Ю-КОНТРОЛ")  # зі скороченого найменування без «ТОВ»

    def test_fop_and_legal_forms(self):
        c = registry.YouScoreRegistry.parse_usr("1234567890", {"name": {"fullName": "ПЕТРЕНКО ІВАН ІВАНОВИЧ"}})
        self.assertEqual((c.legal_form_code, c.name), ("ФОП", "ПЕТРЕНКО ІВАН ІВАНОВИЧ"))
        cases = {
            "Приватне підприємство": "ПП", "ФЕРМЕРСЬКЕ ГОСПОДАРСТВО": "ФГ", "ПРИВАТНЕ АКЦІОНЕРНЕ ТОВАРИСТВО": "ПрАТ",
            "СІЛЬСЬКОГОСПОДАРСЬКЕ ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ": "СТОВ",
            "ПРИВАТНЕ СІЛЬСЬКОГОСПОДАРСЬКЕ ПІДПРИЄМСТВО": "ПСП", "ДОЧІРНЄ ПІДПРИЄМСТВО": "Інше", "": "",
        }
        for text, code in cases.items():
            with self.subTest(text=text):
                self.assertEqual(registry.legal_form_code(text), code)

    def test_states(self):
        self.assertEqual(registry.state_code("Припинено"), registry.STATE_TERMINATED)
        self.assertEqual(registry.state_code("В процесі припинення"), registry.STATE_TERMINATING)
        self.assertEqual(registry.state_code("щось нове"), "")

    def test_not_found_and_pending(self):
        with self.urlopen(http_error(404)):
            self.assertEqual(registry.YouScoreRegistry().lookup("12345678").status, registry.NOT_FOUND)
        with self.urlopen(FakeResponse(202, None)):
            self.assertEqual(registry.YouScoreRegistry().lookup("12345678").status, registry.PENDING)

    def test_http_errors(self):
        for code, exc in [(401, NotConnected), (403, NotConnected), (402, IntegrationError),
                          (429, IntegrationError), (451, IntegrationError), (500, IntegrationError)]:
            with self.subTest(code=code), self.urlopen(http_error(code)), self.assertRaises(exc):
                registry.YouScoreRegistry().lookup("12345678")

    def test_network_and_garbage(self):
        with self.urlopen(socket.timeout("slow")), self.assertRaisesMessage(IntegrationError, "не відповідає"):
            registry.YouScoreRegistry().lookup("12345678")
        with self.urlopen(urllib.error.URLError("dns")), self.assertRaises(IntegrationError):
            registry.YouScoreRegistry().lookup("12345678")
        with self.urlopen(FakeResponse(200, b"<html>")), self.assertRaisesMessage(IntegrationError, "незрозумілу"):
            registry.YouScoreRegistry().lookup("12345678")

    def test_bad_code_never_reaches_service(self):
        with self.urlopen() as opened, self.assertRaises(IntegrationError):
            registry.YouScoreRegistry().lookup("12-34")
        opened.assert_not_called()

    @override_settings(YOUSCORE_API_URL="https://test.example/", YOUSCORE_TIMEOUT="3")
    def test_url_and_timeout_from_settings(self):
        with self.urlopen(FakeResponse(200, USR_EXAMPLE)) as opened:
            registry.YouScoreRegistry().lookup("36192037")
        self.assertEqual(opened.call_args.args[0].full_url, "https://test.example/v1/usr/36192037")
        self.assertEqual(opened.call_args.kwargs["timeout"], 3.0)

    def test_risks(self):
        with self.urlopen(FakeResponse(200, EXPRESS_EXAMPLE)) as opened:
            res = registry.YouScoreRegistry().check_risks("36192037")
        self.assertEqual(opened.call_args.args[0].full_url, "https://api.youscore.com.ua/v1/expressAnalysis/36192037")
        self.assertEqual(res.status, registry.CHECKED)
        self.assertTrue(res.sanctions)
        self.assertEqual([f["level"] for f in res.factors], ["високий", "середній"])
        self.assertEqual(res.url, "https://youscore.com.ua/company/36192037")

    def test_risks_without_sanctions_and_unsafe_url(self):
        data = {"url": "javascript:alert(1)", "features": [
            {"featureId": 25, "caution": "min", "valueCode": 0, "value": "Санкцій немає"}]}
        res = registry.YouScoreRegistry.parse_express(data)
        self.assertIs(res.sanctions, False)
        self.assertEqual(res.factors, ())
        self.assertEqual(res.url, "")
        self.assertIsNone(registry.YouScoreRegistry.parse_express({"features": []}).sanctions)

    def test_lookup_company_caches_found_and_softens_errors(self):
        with self.urlopen(FakeResponse(200, USR_EXAMPLE)) as opened:
            first = registry.lookup_company("36192037")
            second = registry.lookup_company("36192037")
        self.assertEqual(opened.call_count, 1)  # другий раз — з кешу, без платного запиту
        self.assertEqual(first, second)
        with self.urlopen(http_error(500), http_error(500)) as opened:
            self.assertEqual(registry.lookup_company("11111111").status, registry.ERROR)
            self.assertEqual(registry.lookup_company("11111111").status, registry.ERROR)
        self.assertEqual(opened.call_count, 2)  # помилки не кешуємо
        with self.urlopen(http_error(401)):
            self.assertEqual(registry.lookup_company("22222222").status, registry.NOT_CONNECTED)
        with self.urlopen(http_error(429)):
            self.assertEqual(registry.check_company_risks("22222222").status, registry.ERROR)

    @override_settings(YOUSCORE_API_KEY="")
    def test_without_key_not_connected(self):
        with mock.patch.dict(os.environ, {"YOUSCORE_API_KEY": ""}), self.urlopen() as opened:
            self.assertEqual(registry.lookup_company("12345678").status, registry.NOT_CONNECTED)
            self.assertEqual(registry.check_company_risks("12345678").status, registry.NOT_CONNECTED)
        opened.assert_not_called()
