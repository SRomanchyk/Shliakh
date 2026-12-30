"""Спільний довідник точок завантаження й вивантаження (В-1, О-1; хвиля Д-1, рішення 28.12.2026).

Одна точка — один склад, спільна для всіх. Точку вносить будь-хто, хто з неї вантажить чи приймає;
«власник складу» може бути порожнім і може «забрати» точку собі (запит → оператор підтверджує).
Змінює точку лише власник або оператор; інші пропонують виправлення.

Адреса — офіційна адреса об'єкта (з документа на право власності чи оренди) за КАТОТТГ:
область → район → громада → населений пункт, плюс вулиця й номер і мітка на карті.
Координати поки — звичайні числа; на кроці трекінгу перейдемо на PostGIS.
"""

import math
import re
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from companies.models import Company
from companies.validators import validate_scan

# Межі України з невеликим запасом: захист від переплутаних широти й довготи
LAT_MIN, LAT_MAX = Decimal("44.0"), Decimal("52.6")
LNG_MIN, LNG_MAX = Decimal("22.0"), Decimal("40.4")

# Ближче за стільки метрів до наявної точки — імовірно той самий склад (налаштування)
DEFAULT_DUPLICATE_RADIUS_M = 300


def duplicate_radius_m() -> int:
    return int(getattr(settings, "POINT_DUPLICATE_RADIUS_M", DEFAULT_DUPLICATE_RADIUS_M))


def distance_m(lat1, lng1, lat2, lng2) -> float:
    """Відстань між двома точками на Землі, метри (формула гаверсинуса)."""
    lat1, lng1, lat2, lng2 = (math.radians(float(x)) for x in (lat1, lng1, lat2, lng2))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(a))


# --- КАТОТТГ ------------------------------------------------------------------------------------

# Звідки координати центру одиниці КАТОТТГ (points/osm_coords.py)
COORDS_SOURCES = [
    ("osm_place", "OSM: мітка населеного пункту за кодом КАТОТТГ"),
    ("osm_area", "OSM: центр межі за кодом КАТОТТГ"),
    ("osm_name", "OSM: за назвою в області"),
    ("children", "Середнє населених пунктів"),
    ("manual", "Вручну"),
]

class Territory(models.Model):
    """Одиниця Кодифікатора адміністративно-територіальних одиниць та територій територіальних громад
    (КАТОТТГ, Мінрозвитку). Імпорт — `manage.py import_katottg <файл>`; до імпорту — демо-набір."""

    class Category(models.TextChoices):
        OBLAST = "O", "Область / АРК"
        SPECIAL_CITY = "K", "Місто зі спеціальним статусом"
        DISTRICT = "P", "Район"
        HROMADA = "H", "Територіальна громада"
        CITY = "M", "Місто"
        URBAN_VILLAGE = "T", "Селище міського типу"
        SETTLEMENT = "X", "Селище"
        VILLAGE = "C", "Село"
        CITY_DISTRICT = "B", "Район у місті"

    # Населені пункти: точку прив'язують лише до них
    SETTLEMENTS = (Category.CITY, Category.URBAN_VILLAGE, Category.SETTLEMENT, Category.VILLAGE,
                   Category.SPECIAL_CITY, Category.CITY_DISTRICT)
    LEVEL = {"O": 1, "K": 1, "P": 2, "H": 3, "M": 4, "T": 4, "X": 4, "C": 4, "B": 5}
    PREFIX = {"M": "м.", "K": "м.", "T": "смт", "X": "селище", "C": "с."}

    code = models.CharField("код КАТОТТГ", max_length=24, unique=True)
    name = models.CharField("назва", max_length=150, help_text="Як у кодифікаторі, без «обл.», «м.», «с.»")
    category = models.CharField("категорія", max_length=1, choices=Category.choices)
    level = models.PositiveSmallIntegerField("рівень", help_text="1 — область, 2 — район, 3 — громада, "
                                             "4 — населений пункт, 5 — район у місті")
    parent = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True,
                               related_name="children", verbose_name="входить до")
    is_demo = models.BooleanField("демо", default=False,
                                  help_text="Із вбудованого демо-набору; після імпорту офіційного файлу видаляється")
    # Центр одиниці (населеного пункту, громади, області). У кодифікаторі координат немає, тому їх
    # одноразово беремо з OpenStreetMap (© учасники OpenStreetMap, ліцензія ODbL) командою
    # `manage.py import_osm_coords` — див. docs/osm-coordinates.md. Потрібні для радіуса на ринку.
    lat = models.DecimalField("широта центру", max_digits=9, decimal_places=6, null=True, blank=True)
    lng = models.DecimalField("довгота центру", max_digits=9, decimal_places=6, null=True, blank=True)
    coords_source = models.CharField("джерело координат", max_length=12, blank=True, choices=COORDS_SOURCES)

    class Meta:
        verbose_name = "одиниця КАТОТТГ"
        verbose_name_plural = "КАТОТТГ (адміністративно-територіальні одиниці)"
        ordering = ["level", "name"]
        indexes = [models.Index(fields=["category", "name"], name="territory_cat_name")]

    def save(self, *args, **kwargs):
        self.level = self.LEVEL.get(self.category, self.level or 4)
        super().save(*args, **kwargs)

    @property
    def has_coords(self) -> bool:
        return self.lat is not None and self.lng is not None

    @property
    def is_settlement(self) -> bool:
        return self.category in self.SETTLEMENTS

    @property
    def label(self) -> str:
        """«м. Полтава», «Полтавська обл.», «Полтавський р-н», «Мачухівська громада»."""
        c = self.Category
        if self.category == c.OBLAST:
            return self.name if "Республіка" in self.name else f"{self.name} обл."
        if self.category == c.DISTRICT:
            return f"{self.name} р-н"
        if self.category == c.HROMADA:
            return f"{self.name} громада"
        if self.category == c.CITY_DISTRICT:
            return f"{self.name} р-н"
        return f"{self.PREFIX.get(self.category, '')} {self.name}".strip()

    def ancestors(self) -> list["Territory"]:
        """Від області до себе включно."""
        chain, node, seen = [], self, set()
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            chain.append(node)
            node = node.parent
        return list(reversed(chain))

    def ancestor(self, *categories) -> "Territory | None":
        return next((t for t in self.ancestors() if t.category in categories), None)

    @property
    def oblast(self) -> "Territory | None":
        return self.ancestor(self.Category.OBLAST, self.Category.SPECIAL_CITY)

    @property
    def full_label(self) -> str:
        """«с. Мачухи, Полтавський р-н, Полтавська обл.» — без громади (у поштовій адресі її не пишуть)."""
        parts = [t.label for t in reversed(self.ancestors()) if t.category != self.Category.HROMADA]
        return ", ".join(parts)

    def __str__(self):
        return self.full_label


# --- Точка --------------------------------------------------------------------------------------

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_LABELS = {"mon": "Пн", "tue": "Вт", "wed": "Ср", "thu": "Чт", "fri": "Пт", "sat": "Сб", "sun": "Нд"}
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")


def validate_schedule(value) -> None:
    """Графік роботи: {"mon": [["08:00", "20:00"]], ...}; день без записів — вихідний.
    Кілька проміжків на день — для перерви: [["08:00","12:00"],["13:00","20:00"]]."""
    if value in (None, {}):
        return
    if not isinstance(value, dict):
        raise ValidationError("Графік має бути за днями тижня.")
    for day, spans in value.items():
        if day not in DAYS:
            raise ValidationError(f"Невідомий день тижня: {day}.")
        if not isinstance(spans, list):
            raise ValidationError(f"{DAY_LABELS[day]}: потрібен список проміжків.")
        prev_end = ""
        for span in spans:
            if not (isinstance(span, (list, tuple)) and len(span) == 2 and all(isinstance(x, str) for x in span)):
                raise ValidationError(f"{DAY_LABELS[day]}: проміжок має вигляд «з — по».")
            start, end = span
            if not (_TIME.match(start) and _TIME.match(end)) or start == "24:00":
                raise ValidationError(f"{DAY_LABELS[day]}: час у форматі ГГ:ХХ, напр. 08:00.")
            if end <= start:
                raise ValidationError(f"{DAY_LABELS[day]}: кінець ({end}) має бути пізніше за початок ({start}).")
            if prev_end and start < prev_end:
                raise ValidationError(f"{DAY_LABELS[day]}: проміжки перетинаються.")
            prev_end = end


def schedule_text(schedule) -> str:
    """Людською мовою: «Пн–Пт 08:00–20:00; Сб 08:00–14:00; Нд — вихідний» або «Цілодобово»."""
    if not schedule:
        return ""
    def day_text(d):
        spans = schedule.get(d) or []
        return ", ".join(f"{a}–{b}" for a, b in spans) or "вихідний"
    texts = [day_text(d) for d in DAYS]
    if all(t == "00:00–24:00" for t in texts):
        return "Цілодобово"
    groups = []  # підряд однакові дні — разом
    for i, d in enumerate(DAYS):
        if groups and groups[-1][2] == texts[i]:
            groups[-1][1] = d
        else:
            groups.append([d, d, texts[i]])
    parts = []
    for a, b, t in groups:
        days = DAY_LABELS[a] if a == b else f"{DAY_LABELS[a]}–{DAY_LABELS[b]}"
        parts.append(f"{days} {'— ' if t == 'вихідний' else ''}{t}")
    return "; ".join(parts)


def normalize_street(value: str) -> str:
    """Для порівняння адрес: без регістру, без «вул.», «вулиця», лапок і зайвих пробілів."""
    v = (value or "").lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")
    v = re.sub(r"\b(вулиця|вул|проспект|просп|пр-т|провулок|пров|площа|пл|бульвар|бульв|б-р|шосе|узвіз)\b\.?", " ", v)
    v = re.sub(r"[«»\"\.,]", " ", v)
    return " ".join(v.split())


def normalize_building(value: str) -> str:
    return re.sub(r"[\s\-]", "", (value or "").lower()).replace("буд.", "").replace("№", "")


class Point(models.Model):
    class Kind(models.TextChoices):
        ELEVATOR = "elevator", "Елеватор"
        WAREHOUSE = "warehouse", "Склад"
        TERMINAL = "terminal", "Термінал"
        THRESHING = "threshing", "Тік"
        MILL = "mill", "Млин / переробка"
        PORT = "port", "Порт"
        OTHER = "other", "Інше"

    class Use(models.TextChoices):
        LOADING = "loading", "Завантаження"
        UNLOADING = "unloading", "Вивантаження"
        BOTH = "both", "Завантаження й вивантаження"

    class Verification(models.TextChoices):
        UNVERIFIED = "unverified", "Не перевірено"
        VERIFIED = "verified", "Перевірено"

    class TitleDoc(models.TextChoices):
        OWNERSHIP = "ownership", "Право власності"
        LEASE = "lease", "Договір оренди"
        OTHER = "other", "Інший документ"

    class QueueMode(models.TextChoices):
        NONE = "none", "Без черги"
        LIVE = "live", "Жива черга"
        SLOTS = "slots", "Запис на час (слоти)"

    # Хто власник і хто додав. Поле лишилося з назвою company (так його знають API й інші модулі),
    # але тепер це «власник складу» і воно може бути порожнім.
    company = models.ForeignKey(
        Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="points",
        verbose_name="власник складу",
        help_text="Компанія, якій склад належить чи яка його орендує. Порожньо — власник ще не заявив про себе.",
    )
    added_by = models.ForeignKey(
        Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="points_added",
        verbose_name="хто додав",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто вніс (людина)",
    )
    name = models.CharField("назва", max_length=200, help_text="Як її знають водії, напр. «Тік №2, с. Мачухи»")
    kind = models.CharField("тип", max_length=12, choices=Kind.choices)
    use = models.CharField("призначення", max_length=10, choices=Use.choices)

    # Офіційна адреса об'єкта
    settlement = models.ForeignKey(
        Territory, on_delete=models.PROTECT, null=True, blank=True, related_name="points",
        verbose_name="населений пункт (КАТОТТГ)",
    )
    street = models.CharField("вулиця", max_length=200, blank=True, help_text="Напр. «вул. Заводська»")
    building = models.CharField("номер", max_length=30, blank=True, help_text="Будинок, корпус, ділянка")
    address = models.CharField(
        "адреса", max_length=300, blank=True,
        help_text="Складається сама з населеного пункту, вулиці й номера. Для старих точок — як внесли.",
    )
    lat = models.DecimalField(
        "широта", max_digits=9, decimal_places=6,
        validators=[MinValueValidator(LAT_MIN), MaxValueValidator(LAT_MAX)],
    )
    lng = models.DecimalField(
        "довгота", max_digits=9, decimal_places=6,
        validators=[MinValueValidator(LNG_MIN), MaxValueValidator(LNG_MAX)],
    )
    entrance_note = models.CharField(
        "примітки для водіїв", max_length=1000, blank=True,
        help_text="Ворота, рампа, ваги, «в'їзд з боку траси», де чекати черги",
    )

    # Робота точки
    hours = models.CharField("години роботи (текстом)", max_length=200, blank=True,
                             help_text="Якщо заповнено графік — складається з нього")
    schedule = models.JSONField(
        "графік роботи", default=dict, blank=True, validators=[validate_schedule],
        help_text='За днями тижня: {"mon": [["08:00", "20:00"]], ...}; день без проміжків — вихідний',
    )
    # Черга (машин на годину, режим, обов'язковий запис) — окремо для потоків «Приймання» й «Відвантаження»:
    # queues.PointQueueSettings (два потоки черги, рішення 29.12.2026). Тут лише QueueMode як спільний перелік.
    ramps = models.PositiveSmallIntegerField("рамп / постів", default=1)
    has_scales = models.BooleanField("є автомобільні ваги", default=True)
    scales_max_t = models.PositiveSmallIntegerField("ваги до, т", null=True, blank=True)
    contact_name = models.CharField("контактна особа", max_length=150)
    contact_phone = models.CharField("телефон", max_length=20)
    is_active = models.BooleanField("працює", default=True)

    # Акредитація точки оператором
    verification = models.CharField(
        "перевірка", max_length=10, choices=Verification.choices, default=Verification.UNVERIFIED,
    )
    verified_at = models.DateTimeField("перевірено", null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто перевірив",
    )
    verification_note = models.CharField("примітка оператора", max_length=300, blank=True)
    title_doc_kind = models.CharField("документ на об'єкт", max_length=10, choices=TitleDoc.choices, blank=True)
    title_doc_scan = models.FileField(
        "скан документа права власності чи оренди", upload_to="points/title_docs/", blank=True,
        validators=[validate_scan],
    )

    created_at = models.DateTimeField("додано", auto_now_add=True)
    updated_at = models.DateTimeField("змінено", auto_now=True)

    # Зміна цих полів знімає позначку «перевірено»: оператор перевіряв саме адресу й мітку
    ADDRESS_FIELDS = ("settlement", "street", "building", "lat", "lng")

    class Meta:
        verbose_name = "точка завантаження / вивантаження"
        verbose_name_plural = "точки завантаження й вивантаження"
        ordering = ["name", "id"]
        indexes = [models.Index(fields=["lat", "lng"], name="point_lat_lng")]

    def compose_address(self) -> str:
        if not self.settlement_id:
            return self.address
        parts = [p for p in (self.street.strip(), self.building.strip()) if p]
        return ", ".join(parts + [self.settlement.full_label])[:300]

    def clean(self):
        super().clean()
        errors = {}
        if self.has_scales is False and self.scales_max_t:
            self.scales_max_t = None
        if self.settlement_id and not self.settlement.is_settlement:
            errors["settlement"] = "Оберіть населений пункт (місто, селище чи село), а не область чи громаду."
        if self.settlement_id:
            self.address = self.compose_address()
        elif not (self.address or "").strip():
            errors["settlement"] = "Оберіть населений пункт."
        if self.schedule and not errors.get("schedule"):
            try:
                validate_schedule(self.schedule)
                self.hours = schedule_text(self.schedule)[:200]
            except ValidationError:
                pass  # помилку покаже перевірка поля
        if not (self.hours or "").strip() and not self.schedule:
            errors["hours"] = "Вкажіть графік або години роботи."
        if errors:
            raise ValidationError(errors)

    @property
    def for_loading(self) -> bool:
        return self.use in (self.Use.LOADING, self.Use.BOTH)

    @property
    def for_unloading(self) -> bool:
        return self.use in (self.Use.UNLOADING, self.Use.BOTH)

    @property
    def is_verified(self) -> bool:
        return self.verification == self.Verification.VERIFIED

    @property
    def google_maps_url(self) -> str:
        """Кнопка «Відкрити в Google Maps» — без ключів і без вбудованої карти Google."""
        return f"https://www.google.com/maps/search/?api=1&query={self.lat},{self.lng}"

    def can_edit(self, company_ids) -> bool:
        """Змінює власник. Поки власника немає і точку не перевірено — ще й компанія, що її додала
        (виправити власну помилку). Оператор змінює все в адмінці."""
        ids = set(company_ids)
        if self.company_id:
            return self.company_id in ids
        return self.added_by_id in ids and not self.is_verified

    def __str__(self):
        return self.name


def find_duplicates(*, settlement_id, street, building, lat, lng, exclude_pk=None, radius_m=None):
    """Наявні точки, які можуть бути тим самим складом.
    Повертає [(точка, причина)], де причина — "address" (та сама адреса) або "near" (ближче за радіус)."""
    radius = radius_m if radius_m is not None else duplicate_radius_m()
    result, seen = [], set()
    qs = Point.objects.select_related("settlement", "company")
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    street_n, building_n = normalize_street(street), normalize_building(building)
    if settlement_id and street_n:
        for p in qs.filter(settlement_id=settlement_id):
            if normalize_street(p.street) == street_n and normalize_building(p.building) == building_n:
                result.append((p, "address"))
                seen.add(p.pk)
    if lat not in (None, "") and lng not in (None, ""):
        lat, lng = Decimal(str(lat)), Decimal(str(lng))
        d_lat = Decimal(radius / 111_000 + 0.001)
        d_lng = Decimal(radius / (111_000 * max(math.cos(math.radians(float(lat))), 0.2)) + 0.001)
        near = qs.filter(lat__range=(lat - d_lat, lat + d_lat), lng__range=(lng - d_lng, lng + d_lng))
        for p in near:
            if p.pk not in seen and distance_m(lat, lng, p.lat, p.lng) <= radius:
                result.append((p, "near"))
                seen.add(p.pk)
    return result


class PointLink(models.Model):
    """Хто працює з точкою: додав її, користувався в замовленні чи сам додав до «Моїх точок».
    Такі компанії лишаються пов'язаними з точкою й бачать її у «Моїх точках»."""

    class Source(models.TextChoices):
        ADDED = "added", "Додала точку"
        ORDER = "order", "Замовлення через точку"
        MANUAL = "manual", "Додала до своїх точок"
        OWNER = "owner", "Власник складу"

    point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="links", verbose_name="точка")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="point_links",
                                verbose_name="компанія")
    source = models.CharField("звідки зв'язок", max_length=8, choices=Source.choices)
    created_at = models.DateTimeField("з", auto_now_add=True)

    class Meta:
        verbose_name = "зв'язок компанії з точкою"
        verbose_name_plural = "зв'язки компаній з точками"
        constraints = [models.UniqueConstraint(fields=["point", "company"], name="point_link_unique")]

    def __str__(self):
        return f"{self.company} — {self.point}"

    @classmethod
    def ensure(cls, point, company, source) -> "PointLink | None":
        """Додати зв'язок, якщо його ще немає (наявний не змінюємо: перший спосіб знайомства важливіший)."""
        if point is None or company is None:
            return None
        link, _ = cls.objects.get_or_create(point=point, company=company, defaults={"source": source})
        return link


def points_of(company_ids):
    """«Мої точки»: де компанія власник або пов'язана з точкою."""
    ids = list(company_ids)
    return Point.objects.filter(Q(company_id__in=ids) | Q(links__company_id__in=ids)).distinct()


class PointClaim(models.Model):
    """«Це мій склад»: компанія просить записати її власником точки; підтверджує оператор
    за документом права власності чи оренди."""

    class Status(models.TextChoices):
        PENDING = "pending", "Очікує рішення"
        APPROVED = "approved", "Підтверджено"
        REJECTED = "rejected", "Відхилено"

    point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="claims", verbose_name="точка")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="point_claims",
                                verbose_name="компанія")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     related_name="+", verbose_name="хто подав")
    title_doc_kind = models.CharField("документ на об'єкт", max_length=10, choices=Point.TitleDoc.choices,
                                      blank=True)
    title_doc_scan = models.FileField("скан документа", upload_to="points/claims/", blank=True,
                                      validators=[validate_scan])
    note = models.CharField("коментар", max_length=500, blank=True)
    status = models.CharField("стан", max_length=8, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто вирішив")
    decided_at = models.DateTimeField("вирішено", null=True, blank=True)
    decision_note = models.CharField("пояснення рішення", max_length=300, blank=True)
    created_at = models.DateTimeField("подано", auto_now_add=True)

    class Meta:
        verbose_name = "заявка «Це мій склад»"
        verbose_name_plural = "заявки «Це мій склад»"
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(
            fields=["point", "company"], condition=Q(status="pending"), name="point_claim_one_pending",
        )]

    def __str__(self):
        return f"{self.company} → {self.point}"


class PointCorrection(models.Model):
    """«Запропонувати виправлення»: текст бачать власник точки й оператор; автор бачить свої."""

    class Status(models.TextChoices):
        OPEN = "open", "Нове"
        ACCEPTED = "accepted", "Враховано"
        REJECTED = "rejected", "Відхилено"

    point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="corrections", verbose_name="точка")
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, related_name="point_corrections",
                                verbose_name="від компанії")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                               related_name="+", verbose_name="автор")
    text = models.CharField("що виправити", max_length=1000)
    status = models.CharField("стан", max_length=8, choices=Status.choices, default=Status.OPEN)
    reply = models.CharField("відповідь", max_length=500, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+", verbose_name="хто розглянув")
    resolved_at = models.DateTimeField("розглянуто", null=True, blank=True)
    created_at = models.DateTimeField("подано", auto_now_add=True)

    class Meta:
        verbose_name = "пропозиція виправлення точки"
        verbose_name_plural = "пропозиції виправлення точок"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.point}: {self.text[:50]}"


class Route(models.Model):
    """Маршрут дорогами між двома точками (integrations/routing.py): запитуємо один раз і зберігаємо.
    Координати точок на момент запиту — щоб перерахувати маршрут, якщо мітку на карті пересунули."""

    from_point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="+", verbose_name="звідки")
    to_point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="+", verbose_name="куди")
    from_lat = models.DecimalField(max_digits=9, decimal_places=6)
    from_lng = models.DecimalField(max_digits=9, decimal_places=6)
    to_lat = models.DecimalField(max_digits=9, decimal_places=6)
    to_lng = models.DecimalField(max_digits=9, decimal_places=6)
    km = models.DecimalField("відстань дорогами, км", max_digits=7, decimal_places=1)
    path = models.JSONField("лінія доріг", default=list, blank=True)
    provider = models.CharField("сервіс", max_length=20)
    created_at = models.DateTimeField("пораховано", auto_now=True)

    class Meta:
        verbose_name = "маршрут дорогами"
        verbose_name_plural = "маршрути дорогами"
        constraints = [models.UniqueConstraint(fields=["from_point", "to_point"], name="route_unique_pair")]

    def __str__(self):
        return f"{self.from_point} → {self.to_point}: {self.km} км"

    def matches(self, a: Point, b: Point) -> bool:
        return (self.from_lat, self.from_lng, self.to_lat, self.to_lng) == (a.lat, a.lng, b.lat, b.lng)
