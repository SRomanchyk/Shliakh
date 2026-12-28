"""Годинник демо-даних: усі демо-дати рахуються від «опорного дня» показу.

Демо-історію складено навколо 20.12.2026, 13:20 (BASE_DAY, BASE_TIME): рейси №1042 почалися
за 4 дні до того, троє машин зараз у дорозі чи на вивантаженні, решта — у наступні дні.
Команди load_demo_* зсувають усі дати так, щоб опорний день припав на день показу:

- без параметра — сьогодні; машини «в дорозі» виїхали кілька годин тому, прибудуть за кілька годин;
- `--day 2027-01-15` — конкретна дата показу (час доби береться поточний, тож завантажуйте
  демо приблизно за годину до показу);
- у тестах (Django test runner) — завжди BASE_DAY і BASE_TIME, щоб тести не залежали від дати запуску.
"""

import datetime
from zoneinfo import ZoneInfo

from django.core import mail
from django.core.management.base import CommandError
from django.utils import timezone

KYIV = ZoneInfo("Europe/Kyiv")
BASE_DAY = datetime.date(2026, 12, 20)
BASE_TIME = datetime.time(13, 20)

# Частка шляху, яку вже проїхала машина в демо (за держномером тягача)
PROGRESS = {"BH2731EK": 0.62, "BH6604EM": 0.45, "BH1187EP": 1.0}


def in_tests() -> bool:
    """Django під час тестів підміняє пошту й заводить mail.outbox — це надійна ознака тестів."""
    return hasattr(mail, "outbox")


def add_day_argument(parser):
    parser.add_argument(
        "--day", metavar="YYYY-MM-DD", default=None,
        help="Опорний день демо (день показу). За замовчуванням — сьогодні.",
    )


class DemoClock:
    def __init__(self, day: datetime.date, now: datetime.datetime):
        self.day = day
        self.now = now  # «зараз» у демо-історії: до нього машини встигли проїхати частину шляху
        self.shift = day - BASE_DAY

    def date(self, base: datetime.date | str) -> datetime.date:
        """Дата з демо-історії (навколо 20.12.2026) → та сама відносна дата біля дня показу."""
        if isinstance(base, str):
            base = datetime.date.fromisoformat(base)
        return base + self.shift

    def offset(self, days: int) -> datetime.date:
        return self.day + datetime.timedelta(days=days)

    def at(self, day: datetime.date, hhmm: str | None):
        if not hhmm:
            return None
        return datetime.datetime.combine(day, datetime.time.fromisoformat(hhmm), tzinfo=KYIV)

    def __str__(self):
        return f"{self.day:%d.%m.%Y}"


def parse_day(value) -> datetime.date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        raise CommandError(f"Дата показу має бути у форматі РРРР-ММ-ДД, а не «{value}».")


def clock(value=None) -> DemoClock:
    """Годинник за параметром --day (рядок, дата або None)."""
    day = parse_day(value)
    if in_tests():
        day = day or BASE_DAY
        return DemoClock(day, datetime.datetime.combine(day, BASE_TIME, tzinfo=KYIV))
    now = timezone.now().astimezone(KYIV)
    if day is None or day == now.date():
        return DemoClock(now.date(), now)
    return DemoClock(day, datetime.datetime.combine(day, now.time().replace(microsecond=0), tzinfo=KYIV))
