"""Імпорт координат одиниць КАТОТТГ з OpenStreetMap (points/osm_coords.py, команда import_osm_coords)."""

import io
import json
import tempfile
from decimal import Decimal
from pathlib import Path

from django.core.management import CommandError, call_command
from django.test import TestCase

from points.models import Territory

O, P, H = "UA53000000000000001", "UA53080000000000002", "UA53080370000000003"
TOWN, VILLAGE, LOOSE, TWIN, LOST = (
    "UA53080370010000004", "UA53080370020000005", "UA53080370030000006", "UA53080370040000007",
    "UA53080370050000008",
)
H2, LONELY = "UA53080390000000009", "UA53080390010000010"


def node(lat, lon, name, place="village", katotth=None):
    tags = {"name": name, "place": place}
    if katotth:
        tags["katotth"] = katotth
    return {"type": "node", "id": hash((lat, lon)) & 0xFFFFFF, "lat": lat, "lon": lon, "tags": tags}


def relation(lat, lon, name, katotth):
    return {"type": "relation", "id": hash((lat, lon, name)) & 0xFFFFFF, "center": {"lat": lat, "lon": lon},
            "tags": {"name": name, "katotth": katotth, "boundary": "administrative"}}


class OsmCoordsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        for level in (5, 4, 3, 2, 1):  # демо-набір з міграції не потрібен: лише свій маленький зразок
            Territory.objects.filter(is_demo=True, level=level).delete()
        mk =lambda code, name, cat, parent=None: Territory.objects.create(  # noqa: E731
            code=code, name=name, category=cat, parent=parent)
        cls.oblast = mk(O, "Полтавська", "O")
        cls.district = mk(P, "Полтавський", "P", cls.oblast)
        cls.hromada = mk(H, "Мачухівська", "H", cls.district)
        cls.town = mk(TOWN, "Мачухи", "C", cls.hromada)
        cls.village = mk(VILLAGE, "Супрунівка", "C", cls.hromada)
        cls.loose = mk(LOOSE, "Тахтаулове", "C", cls.hromada)
        cls.twin = mk(TWIN, "Кротенки", "C", cls.hromada)
        cls.lost = mk(LOST, "Неіснуюче", "C", cls.hromada)
        cls.hromada2 = mk(H2, "Щербанівська", "H", cls.district)
        cls.lonely = mk(LONELY, "Щербані", "C", cls.hromada2)

    def elements(self):
        return [
            # населений пункт: мітка place за кодом — найкращий варіант (межа з тим самим кодом — ні)
            node(49.5208, 34.4275, "Мачухи", katotth=TOWN),
            relation(49.6000, 34.5000, "Мачухи", TOWN),
            # громада — центр межі
            relation(49.5500, 34.4500, "Мачухівська громада", H),
            # лише межа населеного пункту
            relation(49.5400, 34.5100, "Супрунівка", VILLAGE),
            # застарілий код (немає в кодифікаторі) тієї ж області — за назвою
            node(49.5700, 34.4200, "Тахтаулове", katotth="UA53999999999999999"),
            # той самий код у двох далеких мітках — неоднозначно
            node(49.5000, 34.4000, "Кротенки", katotth=TWIN),
            node(48.0000, 30.0000, "Кротенки", katotth=TWIN),
            # однойменне село далеко від громади — за назвою не беремо
            node(46.0000, 30.0000, "Неіснуюче", katotth="UA53000000000000999"),
            node(49.6500, 34.6000, "Щербані", katotth=LONELY),
            # мітка без place і всякий шум — пропускаємо
            {"type": "node", "id": 1, "lat": 50.45, "lon": 30.52, "tags": {"name": "Київ", "katotth": O}},
            {"type": "way", "id": 2},
        ]

    def run_cmd(self, elements, *args):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ua.json"
            path.write_text(json.dumps({"elements": elements}, ensure_ascii=False), encoding="utf-8")
            out = io.StringIO()
            call_command("import_osm_coords", str(path), *args, stdout=out)
        return out.getvalue()

    def test_match_by_code_name_and_children(self):
        out = self.run_cmd(self.elements())
        get = lambda t: Territory.objects.get(pk=t.pk)  # noqa: E731
        town = get(self.town)
        self.assertEqual((town.lat, town.lng, town.coords_source), (Decimal("49.520800"), Decimal("34.427500"), "osm_place"))
        self.assertEqual(get(self.hromada).coords_source, "osm_area")
        self.assertEqual(get(self.village).coords_source, "osm_area")
        loose = get(self.loose)
        self.assertEqual((loose.lat, loose.coords_source), (Decimal("49.570000"), "osm_name"))
        self.assertIsNone(get(self.twin).lat)       # неоднозначно
        self.assertIsNone(get(self.lost).lat)       # однойменне — далеко від громади
        # громада без межі, район і область — середнє вкладених
        h2 = get(self.hromada2)
        self.assertEqual((h2.lat, h2.coords_source), (Decimal("49.650000"), "children"))
        self.assertEqual(get(self.district).coords_source, "children")
        self.assertEqual(get(self.oblast).coords_source, "children")
        self.assertIn("зіставлено за кодом КАТОТТГ: 3", out)
        self.assertIn("зіставлено за назвою в області: 1", out)
        self.assertIn("неоднозначно (координати не ставили): 1", out)
        self.assertIn("не знайдено в OSM: 1", out)
        self.assertIn("OpenStreetMap", out)

    def test_dry_run_and_manual_kept(self):
        Territory.objects.filter(pk=self.town.pk).update(lat=Decimal("49.1"), lng=Decimal("34.1"), coords_source="manual")
        out = self.run_cmd(self.elements(), "--dry-run")
        self.assertIn("нічого не записано", out)
        self.assertIsNone(Territory.objects.get(pk=self.village.pk).lat)
        self.run_cmd(self.elements())
        town = Territory.objects.get(pk=self.town.pk)
        self.assertEqual((town.lat, town.coords_source), (Decimal("49.100000"), "manual"))

    def test_bad_file(self):
        with self.assertRaises(CommandError):
            call_command("import_osm_coords", "немає-такого-файлу.json", stdout=io.StringIO())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text('{"foo": 1}', encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("import_osm_coords", str(path), stdout=io.StringIO())
