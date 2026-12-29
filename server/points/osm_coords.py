"""Координати одиниць КАТОТТГ з OpenStreetMap (одноразовий імпорт; рішення Сергія 29.12.2026).

Джерело — вивантаження Overpass API у форматі JSON (опис запиту — docs/osm-coordinates.md).
Дані © учасники OpenStreetMap, ліцензія ODbL: посилання на джерело — у docs і в підписі карти.

Як зіставляємо (від надійного до запасного):
1. За кодом КАТОТТГ: в OSM у населених пунктів і меж громад, районів, областей є тег `katotth=UA…`.
   Для населеного пункту беремо мітку `place=*` (центр села чи міста), за її відсутності — центр межі.
   Для громади, району, області — центр межі (relation), за її відсутності — мітку.
   Кілька кандидатів з одним кодом: беремо той, чия назва збігається; якщо й так кілька і вони далі
   за AMBIGUOUS_KM один від одного — «неоднозначно» (координати не ставимо).
2. За назвою — лише для населених пунктів, для яких коду в OSM немає. Кандидати — мітки OSM без коду
   або із застарілим кодом (якого вже немає в кодифікаторі). Область кандидата беремо з перших
   чотирьох знаків застарілого коду; у межах області назва має бути єдиною, а якщо відомий центр
   громади — кандидат не далі NAME_MAX_KM від нього. Без коду взагалі — лише якщо назва єдина на всю
   країну і серед міток, і серед населених пунктів кодифікатора.
3. Громада, район, область без координат — середнє своїх населених пунктів (громад, районів).

Функції не пишуть у базу самі: `match()` повертає план і звіт, команда зберігає (див. команду
`import_osm_coords`). Модель передається параметром — як у points/katottg.py.
"""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .models import distance_m

AMBIGUOUS_KM = 5.0      # кандидати з одним кодом далі одне від одного — неоднозначно
NAME_MAX_KM = 40.0      # збіг за назвою: не далі від центру громади
SETTLEMENT_CATS = {"M", "T", "X", "C", "K", "B"}
PLACE_RANK = {"city": 0, "town": 1, "village": 2, "hamlet": 3}

_APOSTROPHES = re.compile(r"[’ʼ`´‘']")
_CODE = re.compile(r"UA\d{17}")


def norm_name(text: str) -> str:
    """Назва для порівняння: без регістру, однаковий апостроф, ё/є не чіпаємо."""
    return re.sub(r"\s+", " ", _APOSTROPHES.sub("'", str(text or ""))).strip().lower()


@dataclass
class Candidate:
    kind: str            # "node" (мітка place=*) або "relation" (межа)
    lat: float
    lng: float
    name: str
    place: str = ""
    codes: tuple = ()

    @property
    def rank(self) -> int:
        return PLACE_RANK.get(self.place, 9)


def read_elements(path) -> list[dict]:
    """Прочитати JSON Overpass (`{"elements": [...]}`) або простий список елементів."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    elements = data.get("elements") if isinstance(data, dict) else data
    if not isinstance(elements, list):
        raise ValueError("Очікується JSON з Overpass API: об'єкт із полем «elements».")
    return elements


def candidates(elements) -> list[Candidate]:
    out = []
    for e in elements:
        if not isinstance(e, dict):
            continue
        tags = e.get("tags") or {}
        if "lat" in e and "lon" in e:
            lat, lng = e["lat"], e["lon"]
        elif isinstance(e.get("center"), dict):
            lat, lng = e["center"].get("lat"), e["center"].get("lon")
        else:
            continue
        try:
            lat, lng = float(lat), float(lng)
        except (TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            continue
        codes = tuple(dict.fromkeys(_CODE.findall(str(tags.get("katotth") or "").upper())))
        name = tags.get("name:uk") or tags.get("name") or ""
        kind = "node" if e.get("type") == "node" and tags.get("place") in PLACE_RANK else "relation"
        if e.get("type") == "node" and kind != "node":
            continue  # мітка без place=* (напр. адмінцентр країни) — не беремо
        out.append(Candidate(kind=kind, lat=lat, lng=lng, name=name, place=tags.get("place", ""), codes=codes))
    return out


@dataclass
class Report:
    settlements: int = 0
    by_code: int = 0
    by_name: int = 0
    ambiguous: int = 0
    not_found: int = 0
    areas: int = 0
    areas_by_code: int = 0
    areas_by_children: int = 0
    areas_missing: int = 0
    ambiguous_examples: list = field(default_factory=list)
    missing_examples: list = field(default_factory=list)

    def lines(self) -> list[str]:
        s = self.settlements or 1
        return [
            f"Населених пунктів у кодифікаторі: {self.settlements}",
            f"  зіставлено за кодом КАТОТТГ: {self.by_code} ({self.by_code * 100 / s:.1f} %)",
            f"  зіставлено за назвою в області: {self.by_name}",
            f"  неоднозначно (координати не ставили): {self.ambiguous}",
            f"  не знайдено в OSM: {self.not_found}",
            f"Громад, районів, областей: {self.areas}",
            f"  центр межі за кодом: {self.areas_by_code}",
            f"  середнє населених пунктів: {self.areas_by_children}",
            f"  без координат: {self.areas_missing}",
        ]


def _q(x: float) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _spread_km(items) -> float:
    a = items[0]
    return max(distance_m(a.lat, a.lng, b.lat, b.lng) for b in items) / 1000


def _pick(cands, name: str, prefer: str):
    """Один кандидат із кількох з тим самим кодом або None (неоднозначно)."""
    pool = [c for c in cands if c.kind == prefer] or list(cands)
    named = [c for c in pool if norm_name(c.name) == norm_name(name)]
    pool = named or pool
    pool.sort(key=lambda c: c.rank)
    if len(pool) > 1 and _spread_km(pool) > AMBIGUOUS_KM:
        return None
    return pool[0]


def match(Territory, elements) -> tuple[dict[int, tuple[Decimal, Decimal, str]], Report]:
    """План координат {id одиниці: (широта, довгота, джерело)} і звіт. У базу не пише."""
    cands = candidates(elements)
    rows = list(Territory.objects.values_list("id", "code", "name", "category", "parent_id"))
    known_codes = {code for _, code, *_ in rows}
    by_code = defaultdict(list)
    for c in cands:
        for code in c.codes:
            by_code[code].append(c)

    report = Report()
    plan: dict[int, tuple[Decimal, Decimal, str]] = {}
    coords: dict[int, tuple[float, float]] = {}
    info = {pk: (code, name, cat, parent) for pk, code, name, cat, parent in rows}

    # 1. За кодом: спершу межі (центр громади потрібен для перевірки збігу за назвою), потім пункти
    unresolved = []
    ambiguous_ids = set()
    for pk, (code, name, cat, _parent) in info.items():
        is_settlement = cat in SETTLEMENT_CATS
        found = by_code.get(code)
        if not found:
            if is_settlement:
                unresolved.append(pk)
            continue
        c = _pick(found, name, prefer="node" if is_settlement else "relation")
        if c is None:
            ambiguous_ids.add(pk)
            if len(report.ambiguous_examples) < 20:
                report.ambiguous_examples.append(f"{code} {name}: {len(found)} кандидатів далі {AMBIGUOUS_KM:g} км")
            continue
        coords[pk] = (c.lat, c.lng)
        src = "osm_place" if c.kind == "node" else "osm_area"
        plan[pk] = (_q(c.lat), _q(c.lng), src)

    # 2. За назвою — населені пункти без коду в OSM
    def oblast_of(pk):
        seen = set()
        while pk is not None and pk not in seen:
            seen.add(pk)
            code, _n, cat, parent = info[pk]
            if cat in ("O", "K"):
                return code[:4]
            pk = parent
        return None

    def hromada_of(pk):
        seen = set()
        while pk is not None and pk not in seen:
            seen.add(pk)
            _c, _n, cat, parent = info[pk]
            if cat == "H":
                return pk
            pk = parent
        return None

    loose = [c for c in cands if c.kind == "node" and not any(code in known_codes for code in c.codes)]
    by_region_name = defaultdict(list)
    no_region_name = defaultdict(list)
    for c in loose:
        regions = {code[:4] for code in c.codes}
        key = norm_name(c.name)
        if not key:
            continue
        if regions:
            for r in regions:
                by_region_name[(r, key)].append(c)
        else:
            no_region_name[key].append(c)
    territories_by_name = defaultdict(int)
    territories_by_region_name = defaultdict(int)
    for pk, (_code, name, cat, _p) in info.items():
        if cat in SETTLEMENT_CATS:
            territories_by_name[norm_name(name)] += 1
            territories_by_region_name[(oblast_of(pk), norm_name(name))] += 1

    for pk in unresolved:
        code, name, _cat, _parent = info[pk]
        key, region = norm_name(name), oblast_of(pk)
        pool = by_region_name.get((region, key), [])
        if pool and territories_by_region_name[(region, key)] > 1:
            pool = []  # у області кілька однойменних сіл — без коду не розрізнити
        if not pool and territories_by_name[key] == 1 and len(no_region_name.get(key, [])) == 1:
            pool = no_region_name[key]
        h = hromada_of(pk)
        if pool and h in coords:
            pool = [c for c in pool if distance_m(*coords[h], c.lat, c.lng) <= NAME_MAX_KM * 1000]
        if len(pool) == 1:
            c = pool[0]
            coords[pk] = (c.lat, c.lng)
            plan[pk] = (_q(c.lat), _q(c.lng), "osm_name")
            report.by_name += 1
        elif len(pool) > 1:
            ambiguous_ids.add(pk)
            if len(report.ambiguous_examples) < 20:
                report.ambiguous_examples.append(f"{code} {name}: {len(pool)} однойменних міток в області")
        elif len(report.missing_examples) < 20:
            report.missing_examples.append(f"{code} {name}")

    # 3. Громади, райони, області без межі — середнє вкладених (знизу вгору: громада → район → область)
    children = defaultdict(list)
    for pk, (_c, _n, _cat, parent) in info.items():
        if parent is not None:
            children[parent].append(pk)
    for cat in ("H", "P", "O"):
        for pk, (_c, _n, c_cat, _p) in info.items():
            if c_cat != cat or pk in coords:
                continue
            pts = [coords[ch] for ch in children.get(pk, []) if ch in coords]
            if pts:
                lat = sum(p[0] for p in pts) / len(pts)
                lng = sum(p[1] for p in pts) / len(pts)
                coords[pk] = (lat, lng)
                plan[pk] = (_q(lat), _q(lng), "children")

    for pk, (_c, _n, cat, _p) in info.items():
        if cat in SETTLEMENT_CATS:
            report.settlements += 1
            src = plan.get(pk, (None, None, ""))[2]
            if src in ("osm_place", "osm_area"):
                report.by_code += 1
            elif pk in ambiguous_ids and pk not in plan:
                report.ambiguous += 1
            elif pk not in plan:
                report.not_found += 1
        elif cat in ("H", "P", "O"):
            report.areas += 1
            src = plan.get(pk, (None, None, ""))[2]
            if src in ("osm_place", "osm_area"):
                report.areas_by_code += 1
            elif src == "children":
                report.areas_by_children += 1
            else:
                report.areas_missing += 1
    return plan, report


def apply(Territory, plan, *, overwrite_manual=False) -> int:
    """Записати план у базу пачками. Координати, внесені вручну (`manual`), не чіпаємо."""
    objs = []
    manual = set() if overwrite_manual else set(
        Territory.objects.filter(coords_source="manual").values_list("id", flat=True))
    for pk, (lat, lng, src) in plan.items():
        if pk in manual:
            continue
        objs.append(Territory(pk=pk, lat=lat, lng=lng, coords_source=src))
    Territory.objects.bulk_update(objs, ["lat", "lng", "coords_source"], batch_size=2000)
    return len(objs)
