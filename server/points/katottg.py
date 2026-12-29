"""КАТОТТГ: вбудований демо-набір, читання офіційного файлу Мінрозвитку, розбір старих адрес.

Функції приймають модель Territory параметром, щоб їх можна було викликати і з міграції
(там «історична» модель), і з команд.

Офіційний файл (XLSX або CSV) має стовпці: «Перший рівень», «Другий рівень», «Третій рівень»,
«Четвертий рівень», «Додатковий рівень», «Категорія об'єкта», «Назва об'єкта». У кожному рядку
код самого об'єкта — у найглибшому заповненому стовпці рівня, а код батька — у попередньому.
"""

import csv
import io
import re
from pathlib import Path

# --- Демо-набір ----------------------------------------------------------------------------------
# Коди — НЕ справжні (починаються з DEMO), назви — справжні. Лише області й населені пункти з
# демо-даних і тестів. Після імпорту офіційного файлу точки перев'язуються, демо-записи видаляються.
# (код, назва, категорія, код батька)
DEMO_TERRITORIES = [
    # Полтавська
    ("DEMO53", "Полтавська", "O", None),
    ("DEMO5301", "Полтавський", "P", "DEMO53"),
    ("DEMO530101", "Полтавська", "H", "DEMO5301"),
    ("DEMO53010101", "Полтава", "M", "DEMO530101"),
    ("DEMO530102", "Мачухівська", "H", "DEMO5301"),
    ("DEMO53010201", "Мачухи", "C", "DEMO530102"),
    ("DEMO53010202", "Супрунівка", "C", "DEMO530102"),
    ("DEMO5302", "Кременчуцький", "P", "DEMO53"),
    ("DEMO530201", "Кременчуцька", "H", "DEMO5302"),
    ("DEMO53020101", "Кременчук", "M", "DEMO530201"),
    ("DEMO5303", "Миргородський", "P", "DEMO53"),
    ("DEMO530301", "Миргородська", "H", "DEMO5303"),
    ("DEMO53030101", "Миргород", "M", "DEMO530301"),
    # Одеська
    ("DEMO51", "Одеська", "O", None),
    ("DEMO5101", "Одеський", "P", "DEMO51"),
    ("DEMO510101", "Одеська", "H", "DEMO5101"),
    ("DEMO51010101", "Одеса", "M", "DEMO510101"),
    ("DEMO510102", "Чорноморська", "H", "DEMO5101"),
    ("DEMO51010201", "Чорноморськ", "M", "DEMO510102"),
    ("DEMO5102", "Ізмаїльський", "P", "DEMO51"),
    ("DEMO510201", "Ізмаїльська", "H", "DEMO5102"),
    ("DEMO51020101", "Ізмаїл", "M", "DEMO510201"),
    ("DEMO5103", "Білгород-Дністровський", "P", "DEMO51"),
    ("DEMO510301", "Білгород-Дністровська", "H", "DEMO5103"),
    ("DEMO51030101", "Білгород-Дністровський", "M", "DEMO510301"),
    # Дніпропетровська
    ("DEMO12", "Дніпропетровська", "O", None),
    ("DEMO1201", "Дніпровський", "P", "DEMO12"),
    ("DEMO120101", "Дніпровська", "H", "DEMO1201"),
    ("DEMO12010101", "Дніпро", "M", "DEMO120101"),
    ("DEMO1202", "Павлоградський", "P", "DEMO12"),
    ("DEMO120201", "Павлоградська", "H", "DEMO1202"),
    ("DEMO12020101", "Павлоград", "M", "DEMO120201"),
    ("DEMO1203", "Кам'янський", "P", "DEMO12"),
    ("DEMO120301", "Кам'янська", "H", "DEMO1203"),
    ("DEMO12030101", "Кам'янське", "M", "DEMO120301"),
    # Київська і Київ
    ("DEMO32", "Київська", "O", None),
    ("DEMO3201", "Бориспільський", "P", "DEMO32"),
    ("DEMO320101", "Бориспільська", "H", "DEMO3201"),
    ("DEMO32010101", "Бориспіль", "M", "DEMO320101"),
    ("DEMO3202", "Білоцерківський", "P", "DEMO32"),
    ("DEMO320201", "Білоцерківська", "H", "DEMO3202"),
    ("DEMO32020101", "Біла Церква", "M", "DEMO320201"),
    ("DEMO3203", "Фастівський", "P", "DEMO32"),
    ("DEMO320301", "Фастівська", "H", "DEMO3203"),
    ("DEMO32030101", "Фастів", "M", "DEMO320301"),
    ("DEMO80", "Київ", "K", None),
]

LEVEL = {"O": 1, "K": 1, "P": 2, "H": 3, "M": 4, "T": 4, "X": 4, "C": 4, "B": 5}
SETTLEMENT_CATEGORIES = ("M", "T", "X", "C", "K", "B")


def load_demo(Territory) -> int:
    """Створити або оновити демо-набір. Повертає кількість записів."""
    by_code = {}
    for code, name, category, parent in DEMO_TERRITORIES:
        obj, _ = Territory.objects.update_or_create(code=code, defaults={
            "name": name, "category": category, "level": LEVEL[category],
            "parent": by_code.get(parent), "is_demo": True,
        })
        by_code[code] = obj
    return len(by_code)


# --- Офіційний файл -----------------------------------------------------------------------------

# Категорії в офіційному файлі — кириличні літери; у базі — латинські двійники (стабільні коди)
CATEGORY_FROM_FILE = {"О": "O", "К": "K", "Р": "P", "Н": "H", "М": "M", "Т": "T", "Х": "X", "С": "C", "В": "B"}
# Файл від 07.07.2026 уже пише категорії латиницею — приймаємо обидва варіанти
CATEGORY_FROM_FILE.update({latin: latin for latin in CATEGORY_FROM_FILE.values()})
LEVEL_HEADERS = ["перший", "другий", "третій", "четвертий", "додатковий"]
CODE_RE = re.compile(r"^UA\d{17}$")


def _norm(text) -> str:
    return " ".join(str(text or "").replace("\xa0", " ").split()).strip()


def _rows_from_xlsx(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        for row in wb.worksheets[0].iter_rows(values_only=True):
            yield [_norm(c) for c in row]
    finally:
        wb.close()


def _rows_from_csv(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Не вдалося прочитати CSV: невідоме кодування (потрібно UTF-8 або Windows-1251).")
    sample = text[:8192]
    delimiter = max(";,\t", key=sample.count)  # роздільник — той, якого найбільше
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        yield [_norm(c) for c in row]


def read_official(path):
    """Рядки офіційного файлу як (код, назва, категорія, код батька). Порядок — як у файлі
    (батько завжди раніше за дітей). Заголовок шукаємо в перших 20 рядках."""
    path = str(path)
    rows = _rows_from_xlsx(path) if path.lower().endswith((".xlsx", ".xlsm")) else _rows_from_csv(path)
    header = None
    for i, row in enumerate(rows):
        lower = [c.lower() for c in row]
        if header is None:
            if any("категорія" in c for c in lower) and any("назва" in c for c in lower):
                level_cols = [next((j for j, c in enumerate(lower) if c.startswith(h)), None) for h in LEVEL_HEADERS]
                if None in level_cols[:4]:
                    raise ValueError("У заголовку бракує стовпців рівнів («Перший рівень» … «Четвертий рівень»).")
                cat_col = next(j for j, c in enumerate(lower) if "категорія" in c)
                name_col = next(j for j, c in enumerate(lower) if "назва" in c)
                header = (level_cols, cat_col, name_col)
            elif i > 20:
                raise ValueError("Не знайдено рядок заголовка зі стовпцями «Категорія об'єкта» і «Назва об'єкта».")
            continue
        level_cols, cat_col, name_col = header
        codes = [row[j] if j is not None and j < len(row) else "" for j in level_cols]
        filled = [c for c in codes if c]
        if not filled:
            continue
        code = filled[-1]
        parent = filled[-2] if len(filled) > 1 else None
        category = CATEGORY_FROM_FILE.get((row[cat_col] if cat_col < len(row) else "").upper()[:1])
        name = row[name_col] if name_col < len(row) else ""
        if not (CODE_RE.match(code) and category and name):
            continue
        yield code, name, category, parent
    if header is None:
        raise ValueError("Файл порожній або не схожий на КАТОТТГ.")


def import_official(Territory, rows) -> tuple[int, int]:
    """Записати рядки в довідник. Повертає (нових, оновлених)."""
    created = updated = 0
    ids = dict(Territory.objects.filter(is_demo=False).values_list("code", "id"))
    for code, name, category, parent in rows:
        defaults = {"name": name, "category": category, "level": LEVEL[category],
                    "parent_id": ids.get(parent) if parent else None, "is_demo": False}
        obj, was_created = Territory.objects.update_or_create(code=code, defaults=defaults)
        ids[code] = obj.id
        created += was_created
        updated += not was_created
    return created, updated


def relink_demo(Territory, Point) -> tuple[int, int]:
    """Після імпорту: точки з демо-населених пунктів — на справжні (та сама назва, категорія й назва
    області); невикористані демо-записи — видалити. Повертає (перев'язано точок, видалено демо-записів)."""
    moved = 0
    for point in Point.objects.filter(settlement__is_demo=True).select_related("settlement"):
        demo = point.settlement
        oblast = _top(demo)
        names = {demo.name, demo.name.replace("'", "’"), demo.name.replace("’", "'")}  # апостроф «’» чи «'»
        candidates = Territory.objects.filter(is_demo=False, category=demo.category, name__in=names)
        matches = [t for t in candidates
                   if _top(t) and oblast and _top(t).name.replace("’", "'") == oblast.name.replace("’", "'")]
        if len(matches) == 1:
            point.settlement = matches[0]
            point.save(update_fields=["settlement"])
            moved += 1
    removed = 0
    # знизу вгору: спершу населені пункти, потім громади, райони, області
    for level in (5, 4, 3, 2, 1):
        for t in Territory.objects.filter(is_demo=True, level=level):
            if not t.points.exists() and not t.children.exists():
                t.delete()
                removed += 1
    return moved, removed


def _top(t):
    seen = set()
    while t is not None and t.parent_id and t.pk not in seen:
        seen.add(t.pk)
        t = t.parent
    return t


# --- Розбір старих адрес -----------------------------------------------------------------------

_SETTLEMENT_RE = re.compile(r"(?:^|[\s,])(м\.|с\.|смт|селище|сел\.)\s*([А-ЯІЇЄҐ][\w'’ʼ\-]+(?:\s[А-ЯІЇЄҐ][\w'’ʼ\-]+)?)")
_STREET_RE = re.compile(
    r"((?:вул\.|вулиця|просп\.|проспект|пров\.|провулок|пл\.|площа|бульв\.|бульвар|шосе)\s*[^,]+)"
    r"(?:,\s*(\d+[\w/\-]*))?"
)
_PREFIX_CATEGORIES = {"м.": ("M", "K"), "с.": ("C",), "смт": ("T", "X"), "селище": ("X", "T"), "сел.": ("X", "T")}


def parse_legacy_address(address: str):
    """«м. Полтава, вул. Заводська, 12» → ("м.", "Полтава", "вул. Заводська", "12").
    Чого не знайшли — None / порожній рядок."""
    address = address or ""
    m = _SETTLEMENT_RE.search(address)
    prefix, name = (m.group(1), m.group(2)) if m else (None, None)
    s = _STREET_RE.search(address)
    street = s.group(1).strip() if s else ""
    building = (s.group(2) or "").strip() if s else ""
    return prefix, name, street, building


def match_settlement(Territory, address: str):
    """Населений пункт зі старої адреси, якщо він однозначно є в довіднику; інакше None."""
    prefix, name, _, _ = parse_legacy_address(address)
    if not name:
        return None
    cats = _PREFIX_CATEGORIES.get(prefix, SETTLEMENT_CATEGORIES)
    found = list(Territory.objects.filter(name=name, category__in=cats))
    if len(found) > 1:  # однакові назви в різних областях: шукаємо назву області в адресі
        found = [t for t in found if _top(t) and _top(t).name[:6].lower() in address.lower()]
    return found[0] if len(found) == 1 else None


def settlement_for_demo(Territory, demo_code):
    """Населений пункт для демо-даних: справжній із офіційного довідника, якщо його вже імпортовано
    (та сама назва й область), інакше — демо-запис (його створюємо за потреби)."""
    row = next(r for r in DEMO_TERRITORIES if r[0] == demo_code)
    oblast_code = demo_code[:6]
    oblast_name = next(r[1] for r in DEMO_TERRITORIES if r[0] == oblast_code)
    if Territory.objects.filter(is_demo=False).exists():
        # Офіційний кодифікатор пише апостроф як «’» (U+2019), демо-набір — як «'»: порівнюємо без різниці
        names = {row[1], row[1].replace("'", "’"), row[1].replace("’", "'")}
        for t in Territory.objects.filter(is_demo=False, name__in=names, category=row[2]):
            top = _top(t)
            if top is not None and top.name.replace("’", "'") == oblast_name.replace("’", "'"):
                return t
    if not Territory.objects.filter(code=demo_code).exists():
        load_demo(Territory)
    return Territory.objects.get(code=demo_code)
