"""Вивантаження реєстрів у файл: Excel (.xlsx) — основний формат, CSV — запасний (?format=csv).

Кожен реєстр описується однаково: аркуші (Sheet) з колонками (Col) і рядками (будь-який ітератор
списків значень). Звідси файл збирається в будь-якому з двох форматів, тож права й фільтри живуть
лише в описі реєстру (report_views.py), а не в коді формату.

Excel:
- справжні числа й дати (сумувати, сортувати й фільтрувати можна одразу), формати грн і тонн;
- заголовок жирний і закріплений, автофільтр, ширина колонок, назва аркуша;
- режим write_only openpyxl: рядки пишуться у тимчасовий файл на диску, а не тримаються в пам'яті;
- текст завжди лишається текстом: значення, що починається з =, +, -, @, не стає формулою.

CSV — як раніше: UTF-8 з BOM, «;», десяткова кома, дати ДД.ММ.РРРР; віддається потоково.
"""

import csv
import datetime
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from django.http import FileResponse, StreamingHttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from rest_framework.exceptions import ValidationError

# --- Опис реєстру -------------------------------------------------------------------------------

TEXT, DATE, DATETIME, INT, TONNES, UAH, HOURS, PERCENT, DECIMAL = (
    "text", "date", "datetime", "int", "t", "uah", "hours", "percent", "decimal",
)
NUMERIC = {INT, TONNES, UAH, HOURS, PERCENT, DECIMAL}

# Формати чисел і дат Excel. Роздільники тисяч і десяткова кома — за мовою Excel користувача.
NUMBER_FORMAT = {
    DATE: "DD.MM.YYYY",
    DATETIME: "DD.MM.YYYY HH:MM",
    INT: "0",
    TONNES: "#,##0.000",
    UAH: "#,##0.00",
    HOURS: "0.00",
    PERCENT: "0.00",
    DECIMAL: "0.0#####",
}
WIDTH = {TEXT: 18, DATE: 11, DATETIME: 16, INT: 9, TONNES: 11, UAH: 13, HOURS: 10, PERCENT: 9, DECIMAL: 11}
MAX_WIDTH = 40
MAX_TEXT = 32767  # більше Excel не вміщує в клітинку
FORMULA_START = ("=", "+", "-", "@")

XLSX = "xlsx"
CSV = "csv"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass
class Col:
    title: str
    kind: str = TEXT
    width: int | None = None  # None — за видом і довжиною заголовка


@dataclass
class Sheet:
    title: str
    cols: list[Col]
    rows: Iterable = field(default_factory=list)
    key: str = ""  # для ?format=csv&sheet=… у реєстрах з кількома аркушами


@dataclass
class Export:
    name: str  # латиницею, для назви файлу: shliakh-<name>-<дата>.xlsx
    sheets: list[Sheet]


def text(value) -> str:
    """Текст без керівних символів і зайвих пробілів (переноси рядків — пробілом)."""
    return ILLEGAL_CHARACTERS_RE.sub("", " ".join(str(value).split()))


# --- CSV ----------------------------------------------------------------------------------------

BOM = "\ufeff"


def cell(value) -> str:
    """Значення клітинки CSV для Excel українською."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "так" if value else "ні"
    if isinstance(value, (Decimal, int, float)):
        value_text = f"{value:f}" if isinstance(value, Decimal) else str(value)
        return value_text.replace(".", ",")
    if isinstance(value, datetime.datetime):
        return timezone.localtime(value).strftime("%d.%m.%Y %H:%M")
    if isinstance(value, datetime.date):
        return value.strftime("%d.%m.%Y")
    value_text = text(value)
    # Текст, що починається з =, +, -, @, Excel сприйме як формулу: назва компанії чи коментар
    # не мають виконуватися. Апостроф на початку Excel показує як звичайний текст.
    if value_text[:1] in FORMULA_START:
        value_text = "'" + value_text
    return value_text


class _Echo:
    """«Файл», що лише повертає записаний рядок: csv.writer пише, ми віддаємо частинами."""

    def write(self, value):
        return value


def _csv_stream(sheet: Sheet):
    writer = csv.writer(_Echo(), delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    yield BOM + writer.writerow([c.title for c in sheet.cols])
    for row in sheet.rows:
        yield writer.writerow([cell(v) for v in row])


# --- Excel --------------------------------------------------------------------------------------

HEADER_FONT = Font(bold=True)
HEADER_FILL = PatternFill("solid", fgColor="EEF2F1")
HEADER_ALIGN = Alignment(wrap_text=True, vertical="top")


def sheet_title(title: str) -> str:
    """Назва аркуша: до 31 знака, без символів, яких Excel не дозволяє."""
    return re.sub(r"[\[\]:*?/\\]", " ", title).strip()[:31] or "Аркуш"


def _width(col: Col) -> int:
    if col.width:
        return col.width
    return min(MAX_WIDTH, max(WIDTH[col.kind], len(col.title) + 2 if len(col.title) < 24 else 24))


def _xlsx_value(ws, value, kind):
    """Значення клітинки Excel: число — числом, дата — датою, текст — завжди текстом."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "так" if value else "ні"
    if kind in NUMERIC and isinstance(value, (Decimal, int, float)):
        c = WriteOnlyCell(ws, value=value)
        c.number_format = NUMBER_FORMAT[kind]
        return c
    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.make_naive(value)  # Excel не знає часових поясів: показуємо київський час
        c = WriteOnlyCell(ws, value=value)
        c.number_format = NUMBER_FORMAT[DATETIME]
        return c
    if isinstance(value, datetime.date):
        c = WriteOnlyCell(ws, value=value)
        c.number_format = NUMBER_FORMAT[DATE]
        return c
    if isinstance(value, (Decimal, int, float)):
        return value
    value_text = text(value)[:MAX_TEXT]
    if value_text[:1] in FORMULA_START:
        # openpyxl зробив би з «=…» формулу; явно позначаємо клітинку як текст, а «префікс лапки»
        # не дасть Excel перетворити її на формулу, навіть якщо людина відредагує клітинку.
        c = WriteOnlyCell(ws, value=value_text)
        c.data_type = "s"
        c.quotePrefix = True
        return c
    return value_text


def _write_sheet(wb: Workbook, sheet: Sheet) -> None:
    ws = wb.create_sheet(sheet_title(sheet.title))
    # У режимі write_only ширину й закріплення задаємо до першого рядка
    for i, col in enumerate(sheet.cols, start=1):
        ws.column_dimensions[get_column_letter(i)].width = _width(col)
    ws.freeze_panes = "A2"
    header = []
    for col in sheet.cols:
        c = WriteOnlyCell(ws, value=col.title)
        c.font, c.fill, c.alignment = HEADER_FONT, HEADER_FILL, HEADER_ALIGN
        header.append(c)
    ws.append(header)
    kinds = [c.kind for c in sheet.cols]
    count = 0
    for row in sheet.rows:
        ws.append([_xlsx_value(ws, v, k) for v, k in zip(row, kinds)])
        count += 1
    ws.auto_filter.ref = f"A1:{get_column_letter(len(sheet.cols))}{count + 1}"


def filename(name: str, ext: str) -> str:
    return f"shliakh-{name}-{timezone.localdate():%Y-%m-%d}.{ext}"


def _no_cache(response):
    response["Cache-Control"] = "no-store"  # фінансові й персональні дані не кешуємо
    return response


def xlsx_response(export: Export) -> FileResponse:
    wb = Workbook(write_only=True)
    for sheet in export.sheets:
        _write_sheet(wb, sheet)
    tmp = tempfile.TemporaryFile()  # FileResponse закриє (і видалить) файл, коли віддасть його
    wb.save(tmp)
    tmp.seek(0)
    response = FileResponse(tmp, as_attachment=True, filename=filename(export.name, XLSX), content_type=XLSX_TYPE)
    return _no_cache(response)


def csv_response(export: Export, sheet_key: str | None = None) -> StreamingHttpResponse:
    sheet = export.sheets[0]
    if sheet_key:
        sheet = next((s for s in export.sheets if s.key == sheet_key), None)
        if sheet is None:
            raise ValidationError({"detail": "Невідомий аркуш: " + ", ".join(s.key for s in export.sheets if s.key)})
    name = f"{export.name}-{sheet.key}" if len(export.sheets) > 1 and sheet.key else export.name
    response = StreamingHttpResponse(_csv_stream(sheet), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename(name, CSV)}"'
    return _no_cache(response)


def response(export: Export, params):
    """Файл у форматі з ?format= (xlsx — типово, csv — запасний)."""
    fmt = (params.get("format") or XLSX).lower()
    if fmt == XLSX:
        return xlsx_response(export)
    if fmt == CSV:
        return csv_response(export, params.get("sheet"))
    raise ValidationError({"detail": "Формат файлу — xlsx або csv."})
