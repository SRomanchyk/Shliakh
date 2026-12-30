"""Автопарк перевізника (А-1 … А-4).

Тягач, причіп і водій реєструються окремо. Хто їде на тягачі й який причіп
до нього зчеплено, задають прив'язки з періодами «з … по …» (дати включно;
порожнє «по» означає, що прив'язка діє досі).
"""

import datetime
import hashlib
import secrets
import time
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import DatabaseError, models, transaction
from django.db.models import Q
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from companies.models import Company

from .validators import (
    INITIAL_LICENSE_CATEGORIES,
    normalize_plate,
    parse_categories,
    scan_validator,
    validate_categories,
    validate_plate,
    validate_vin,
)

CARRIERS = {"is_carrier": True}


# --- Довідники оператора (ОП-4): типи кузова й категорії посвідчень --------------------------
#
# Поля «тип кузова» в причепі, замовленні й довіднику вантажів, як і раніше, зберігають короткий
# код («grain», «tent»…). Довідник задає, які коди існують, їхні назви й порядок. Тому наявні
# записи не переносилися: змінився лише перелік допустимих значень — тепер він у базі.

class CatalogEntry(models.Model):
    code = models.CharField("код", max_length=10, unique=True,
                            help_text="Короткий латинський код; після створення не змінюється")
    name = models.CharField("назва", max_length=100)
    is_active = models.BooleanField(
        "активний", default=True,
        help_text="Неактивний не пропонується в нових записах, але наявні записи з ним лишаються",
    )
    sort_order = models.PositiveSmallIntegerField("порядок", default=0)

    class Meta:
        abstract = True
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class BodyType(CatalogEntry):
    """Тип кузова: визначається причепом; замовлення вимагає потрібний тип."""

    class Meta(CatalogEntry.Meta):
        verbose_name = "тип кузова"
        verbose_name_plural = "довідник типів кузова"


class LicenseCategory(CatalogEntry):
    """Категорія посвідчення водія."""

    code = models.CharField("код", max_length=5, unique=True, help_text="Напр. C, CE; після створення не змінюється")

    class Meta(CatalogEntry.Meta):
        verbose_name = "категорія посвідчення"
        verbose_name_plural = "довідник категорій посвідчень"


# Довідники читаються дуже часто (кожна назва кузова в списках), а змінюються рідко:
# тримаємо їх у пам'яті процесу CACHE_SECONDS і скидаємо одразу після зміни в адмінці.
CACHE_SECONDS = 30
_catalog_cache: dict[type, tuple[float, list[tuple[str, str, bool]]]] = {}


def catalog_entries(model) -> list[tuple[str, str, bool]]:
    """[(код, назва, активний)] у порядку довідника. Поки таблиці ще немає (перший migrate) —
    початкові значення з коду."""
    hit = _catalog_cache.get(model)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        rows = list(model.objects.order_by("sort_order", "name").values_list("code", "name", "is_active"))
    except DatabaseError:
        return [(c, n, True) for c, n in INITIAL[model]]
    _catalog_cache[model] = (time.monotonic() + CACHE_SECONDS, rows)
    return rows


def clear_catalog_cache(*_args, **_kwargs) -> None:
    _catalog_cache.clear()


def body_choices() -> list[tuple[str, str]]:
    """Варіанти поля «тип кузова»: усі записи довідника (і неактивні — для наявних даних)."""
    return [(c, n) for c, n, _ in catalog_entries(BodyType)]


def active_codes(model) -> set[str]:
    return {c for c, _, active in catalog_entries(model) if active}


def all_codes(model) -> set[str]:
    return {c for c, _, _ in catalog_entries(model)}


def require_active(model, code: str, field: str) -> None:
    """Новий запис не може взяти неактивне значення довідника."""
    if code and code in all_codes(model) and code not in active_codes(model):
        raise ValidationError({field: f"Значення «{code}» вимкнено оператором у довіднику. Оберіть інше."})


@receiver([post_save, post_delete], sender=BodyType)
@receiver([post_save, post_delete], sender=LicenseCategory)
def _catalog_changed(**kwargs):
    clear_catalog_cache()


class Ownership(models.TextChoices):
    OWN = "own", "Власність"
    LEASING = "leasing", "Лізинг"
    RENT = "rent", "Оренда"


# --- Документи ТЗ: перевірка оператором і блокування (рішення 28.12.2026, «Документи на ТЗ») ---------
#
# Поля, зміна яких робить попередню перевірку оператора неактуальною: перевізник вніс новий документ —
# оператор дивиться ще раз (черга «потребує уваги» → «документи на перевірці»).
VEHICLE_DOC_FIELDS = ("plate", "reg_cert_number", "reg_cert_scan", "ownership", "ownership_doc",
                      "ownership_valid_to", "ownership_scan", "vin")
DRIVER_DOC_FIELDS = ("license_number", "license_categories", "license_valid_to", "license_scan", "medical_valid_to")


class DocReview(models.Model):
    """Перевірка документів оператором і блокування. Спільне для тягача, причепа й водія."""

    doc_fields: tuple[str, ...] = ()

    docs_verified_at = models.DateTimeField(
        "документи перевірено оператором", null=True, blank=True,
        help_text="Скидається сам, щойно перевізник змінить документ чи скан",
    )
    docs_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто перевірив",
    )
    blocked_at = models.DateTimeField(
        "заблоковано оператором", null=True, blank=True,
        help_text="Заблокований не призначається на нові рейси; рейси, що вже в дорозі, довозить",
    )
    blocked_reason = models.CharField("причина блокування", max_length=300, blank=True)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        """Змінився документ чи скан — попередня перевірка оператора вже не про цей документ."""
        if self.pk and self.docs_verified_at and not kwargs.get("update_fields"):
            old = type(self).objects.filter(pk=self.pk).values(*self.doc_fields).first()
            if old and any(str(old[f] or "") != str(getattr(self, f) or "") for f in self.doc_fields):
                self.docs_verified_at = None
                self.docs_verified_by = None
        super().save(*args, **kwargs)


class Vehicle(DocReview):
    """Спільне для тягача й причепа: номер, техпаспорт і право власності."""

    doc_fields = VEHICLE_DOC_FIELDS

    carrier = models.ForeignKey(
        Company, on_delete=models.PROTECT, limit_choices_to=CARRIERS, verbose_name="перевізник"
    )
    make_model = models.CharField("марка й модель", max_length=100)
    plate = models.CharField(
        "держномер", max_length=12, validators=[validate_plate],
        help_text="Можна вводити кирилицею чи латиницею, з пробілами чи без. Унікальний серед записів, "
                  "що не архівовано (продана машина звільняє номер)",
    )
    year = models.PositiveSmallIntegerField(
        "рік випуску", null=True, blank=True,
        validators=[MinValueValidator(1970), MaxValueValidator(2100)],
    )
    reg_cert_number = models.CharField(
        "свідоцтво про реєстрацію ТЗ", max_length=20, help_text="Серія й номер, напр. САА 512734"
    )
    reg_cert_scan = models.FileField(
        "скан свідоцтва", upload_to="fleet/reg_certs/", blank=True, validators=[scan_validator]
    )
    ownership = models.CharField("право", max_length=10, choices=Ownership.choices, default=Ownership.OWN)
    ownership_doc = models.CharField(
        "документ права власності / користування", max_length=200, blank=True,
        help_text="Для лізингу й оренди — номер і дата договору",
    )
    ownership_valid_to = models.DateField("право діє до", null=True, blank=True)
    ownership_scan = models.FileField(
        "скан документа права", upload_to="fleet/ownership/", blank=True, validators=[scan_validator]
    )
    is_active = models.BooleanField("в роботі", default=True)
    created_at = models.DateTimeField("додано", auto_now_add=True)
    # Продаж машини (рішення 29.12.2026, хвиля 2): оператор архівує старий запис — він виводиться з роботи,
    # історія рейсів лишається, а держномер і VIN звільняються для нового власника (fleet/transfer.py).
    archived_at = models.DateTimeField(
        "архівовано оператором", null=True, blank=True, editable=False,
        help_text="Машину продано чи передано: запис лише для історії, номер і VIN вільні",
    )
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        editable=False, verbose_name="хто архівував",
    )
    archived_reason = models.CharField("причина архівування", max_length=300, blank=True, editable=False)
    transferred_to = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", editable=False,
        verbose_name="передано в запис",
    )

    noun = "машина"

    class Meta:
        abstract = True
        ordering = ["carrier__name", "plate"]
        constraints = [
            models.UniqueConstraint(fields=["plate"], condition=Q(archived_at__isnull=True),
                                    name="%(app_label)s_%(class)s_plate_live"),
        ]

    def clean(self):
        super().clean()
        self.plate = normalize_plate(self.plate)
        if self.ownership != Ownership.OWN and not self.ownership_doc:
            raise ValidationError(
                {"ownership_doc": "Для лізингу чи оренди вкажіть договір."}
            )
        if self.archived_at and self.is_active:
            raise ValidationError({"is_active": "Запис архівовано оператором (машину продано чи передано): "
                                                "повернути його в роботу не можна."})
        errors = {f: [m] for f, label in self.live_unique if (m := self.taken_message(f, label))}
        if errors:
            raise ValidationError(errors)

    # Поля, унікальні серед живих (не архівованих) записів: (поле, як назвати в повідомленні)
    live_unique: tuple[tuple[str, str], ...] = (("plate", "держномером"),)

    def taken_message(self, field: str, label: str) -> str | None:
        """Номер чи VIN уже має інший живий запис. Перевізник бачить зрозуміле повідомлення без назви іншого
        перевізника; помилка в полі вимикає однотипну перевірку унікальності Django (без дубля повідомлення)."""
        value = getattr(self, field)
        if self.archived_at or not value:
            return None
        qs = type(self).objects.filter(**{field: value}, archived_at__isnull=True)
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        other = qs.only("carrier_id").first()
        if other is None:
            return None
        if self.carrier_id and other.carrier_id == self.carrier_id:
            return f"У вашому автопарку вже є {self.noun} з {label} {value}."
        return (f"{self.noun.capitalize()} з {label} {value} уже зареєстровано на іншого перевізника. "
                "Якщо ви купили чи взяли цю машину в оренду — зверніться до оператора платформи: він передасть "
                "або архівує старий запис.")

    def __str__(self):
        return f"{self.plate} {self.make_model}"


class Tractor(Vehicle):
    """Тягач (А-1). Тип кузова визначає причіп, а не тягач."""

    vin = models.CharField("VIN", max_length=17, validators=[validate_vin],
                           help_text="Унікальний серед записів, що не архівовано")

    noun = "тягач"
    live_unique = (("plate", "держномером"), ("vin", "VIN"))

    class Meta(Vehicle.Meta):
        verbose_name = "тягач"
        verbose_name_plural = "тягачі"
        constraints = [
            *Vehicle.Meta.constraints,
            models.UniqueConstraint(fields=["vin"], condition=Q(archived_at__isnull=True),
                                    name="fleet_tractor_vin_live"),
        ]

    def clean(self):
        self.vin = (self.vin or "").upper()
        super().clean()

    def driver_on(self, day: datetime.date):
        a = self.driver_assignments.filter(active_on(day)).select_related("driver").first()
        return a.driver if a else None

    def trailer_on(self, day: datetime.date):
        c = self.trailer_couplings.filter(active_on(day)).select_related("trailer").first()
        return c.trailer if c else None


class Trailer(Vehicle):
    """Причіп або напівпричіп (А-2)."""

    class Kind(models.TextChoices):
        SEMI = "semi", "Напівпричіп"
        TRAILER = "trailer", "Причіп"

    class Body(models.TextChoices):
        """Початкові коди довідника типів кузова. Повний перелік — у таблиці BodyType (адмінка);
        на ці коди спираються правила (напр. рефрижератору потрібна температура)."""
        GRAIN = "grain", "Зерновоз"
        TENT = "tent", "Тент"
        REEFER = "reefer", "Рефрижератор"
        TANK = "tank", "Цистерна"
        FLATBED = "flatbed", "Бортовий"

    kind = models.CharField("вид", max_length=10, choices=Kind.choices, default=Kind.SEMI)
    body = models.CharField("тип кузова", max_length=10, choices=body_choices)
    capacity_t = models.DecimalField(
        "вантажопідйомність, т", max_digits=5, decimal_places=2,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )
    volume_m3 = models.DecimalField("об'єм, м³", max_digits=5, decimal_places=1, null=True, blank=True)
    vin = models.CharField("VIN / заводський номер", max_length=30, blank=True)

    noun = "причіп"

    class Meta(Vehicle.Meta):
        verbose_name = "причіп"
        verbose_name_plural = "причепи"

    def clean(self):
        super().clean()
        if self.pk is None:
            require_active(BodyType, self.body, "body")

    def __str__(self):
        capacity = f"{Decimal(self.capacity_t).normalize():f}"  # 25.00 → 25, 26.50 → 26.5
        return f"{self.plate} {self.get_body_display().lower()} {capacity} т"


class Driver(DocReview):
    """Водій перевізника (А-3). Доступ до мобільної сторінки — DriverAccess."""

    doc_fields = DRIVER_DOC_FIELDS

    carrier = models.ForeignKey(
        Company, on_delete=models.PROTECT, limit_choices_to=CARRIERS, verbose_name="перевізник"
    )
    last_name = models.CharField("прізвище", max_length=100)
    first_name = models.CharField("ім'я", max_length=100)
    middle_name = models.CharField("по батькові", max_length=100, blank=True)
    phone = models.CharField("телефон", max_length=20)
    license_number = models.CharField(
        "посвідчення водія", max_length=20, unique=True, help_text="Серія й номер, напр. ВХК 418230"
    )
    license_categories = models.CharField(
        "категорії", max_length=40, validators=[validate_categories], help_text="Через кому: B, C, CE"
    )
    license_valid_to = models.DateField("посвідчення дійсне до")
    license_scan = models.FileField(
        "скан посвідчення", upload_to="fleet/licenses/", blank=True, validators=[scan_validator]
    )
    medical_valid_to = models.DateField("медична довідка до", null=True, blank=True)
    is_active = models.BooleanField("працює", default=True)
    created_at = models.DateTimeField("додано", auto_now_add=True)

    class Meta:
        verbose_name = "водій"
        verbose_name_plural = "водії"
        ordering = ["carrier__name", "last_name", "first_name"]

    def clean(self):
        super().clean()
        self.license_categories = ", ".join(parse_categories(self.license_categories))
        if self.pk is None:
            off = [c for c in self.categories if c not in active_codes(LicenseCategory)]
            if off and not set(off) - all_codes(LicenseCategory):  # невідомі вже відхилив валідатор
                raise ValidationError({"license_categories": f"Категорії вимкнено в довіднику: {', '.join(off)}."})

    @property
    def categories(self) -> list[str]:
        return parse_categories(self.license_categories)

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)

    def __str__(self):
        return f"{self.last_name} {self.first_name}"


# Початкові значення довідників: засівають таблиці міграцією й діють, поки таблиць ще немає.
INITIAL = {BodyType: list(Trailer.Body.choices), LicenseCategory: INITIAL_LICENSE_CATEGORIES}


def active_on(day: datetime.date) -> Q:
    """Умова «прив'язка діяла в цей день»."""
    return Q(date_from__lte=day) & (Q(date_to__isnull=True) | Q(date_to__gte=day))


class Period(models.Model):
    """Прив'язка на період. При збереженні нової прив'язки відкрита попередня
    закривається днем раніше — так водія чи причіп міняють «одним рухом»."""

    date_from = models.DateField("з")
    date_to = models.DateField("по", null=True, blank=True, help_text="Порожньо — діє досі")
    note = models.CharField("примітка", max_length=200, blank=True)

    # Поля, за якими періоди не можуть перетинатися (задають нащадки)
    exclusive_sides: tuple[str, ...] = ()

    class Meta:
        abstract = True
        ordering = ["-date_from"]

    def _side_label(self, field: str) -> str:
        return self._meta.get_field(field).verbose_name

    def _others(self, field: str):
        qs = type(self).objects.filter(**{field: getattr(self, field)})
        return qs.exclude(pk=self.pk) if self.pk else qs

    def _to_close(self, field: str):
        """Відкриті прив'язки, що почалися раніше: їх буде закрито автоматично.
        Лише коли нова прив'язка сама відкрита («з дати X — новий водій»)."""
        if self.date_to is not None:
            return self._others(field).none()
        return self._others(field).filter(date_to__isnull=True, date_from__lt=self.date_from)

    def clean(self):
        super().clean()
        if self.date_from is None:
            return
        if self.date_to and self.date_to < self.date_from:
            raise ValidationError({"date_to": "Дата «по» не може бути раніше дати «з»."})
        for field in self.exclusive_sides:
            if getattr(self, f"{field}_id", None) is None:
                continue
            auto_closed = self._to_close(field).values_list("pk", flat=True)
            overlap = self._others(field).exclude(pk__in=list(auto_closed)).filter(
                Q(date_to__isnull=True) | Q(date_to__gte=self.date_from)
            )
            if self.date_to:
                overlap = overlap.filter(date_from__lte=self.date_to)
            clash = overlap.first()
            if clash:
                raise ValidationError(
                    f"Перетин періодів: {self._side_label(field)} {getattr(self, field)} "
                    f"уже прив'язаний ({clash.period_display}). Змініть дати."
                )

    def save(self, *args, **kwargs):
        with transaction.atomic():
            for field in self.exclusive_sides:
                self._to_close(field).update(date_to=self.date_from - datetime.timedelta(days=1))
            super().save(*args, **kwargs)

    @property
    def period_display(self) -> str:
        start = self.date_from.strftime("%d.%m.%Y")
        end = self.date_to.strftime("%d.%m.%Y") if self.date_to else "досі"
        return f"з {start} по {end}"


class DriverAssignment(Period):
    """Водій на тягачі на період (А-4)."""

    tractor = models.ForeignKey(
        Tractor, on_delete=models.CASCADE, related_name="driver_assignments", verbose_name="тягач"
    )
    driver = models.ForeignKey(
        Driver, on_delete=models.CASCADE, related_name="assignments", verbose_name="водій"
    )
    exclusive_sides = ("tractor", "driver")

    class Meta(Period.Meta):
        verbose_name = "водій на тягачі"
        verbose_name_plural = "водії на тягачах"

    def clean(self):
        if self.tractor_id and self.driver_id:
            if self.driver.carrier_id != self.tractor.carrier_id:
                raise ValidationError(
                    "Водій і тягач мають належати одному перевізнику: субпідрядники заборонені."
                )
            if "CE" not in self.driver.categories:
                raise ValidationError(
                    f"У водія {self.driver} немає категорії CE, потрібної для тягача з напівпричепом."
                )
            if self.date_from and self.driver.license_valid_to < self.date_from:
                raise ValidationError(
                    f"Посвідчення водія {self.driver} недійсне з "
                    f"{self.driver.license_valid_to:%d.%m.%Y}."
                )
        super().clean()

    def __str__(self):
        return f"{self.driver} на {self.tractor.plate}, {self.period_display}"


class TrailerCoupling(Period):
    """Причіп зчеплений з тягачем на період (А-4)."""

    tractor = models.ForeignKey(
        Tractor, on_delete=models.CASCADE, related_name="trailer_couplings", verbose_name="тягач"
    )
    trailer = models.ForeignKey(
        Trailer, on_delete=models.CASCADE, related_name="couplings", verbose_name="причіп"
    )
    exclusive_sides = ("tractor", "trailer")

    class Meta(Period.Meta):
        verbose_name = "причіп на тягачі"
        verbose_name_plural = "причепи на тягачах"

    def clean(self):
        if self.tractor_id and self.trailer_id and self.trailer.carrier_id != self.tractor.carrier_id:
            raise ValidationError(
                "Причіп і тягач мають належати одному перевізнику: субпідрядники заборонені."
            )
        super().clean()

    def __str__(self):
        return f"{self.trailer.plate} на {self.tractor.plate}, {self.period_display}"


class DriverAccess(models.Model):
    """Доступ водія до мобільної сторінки (Д-1…Д-4) за особистим посиланням /d/<токен>.

    Посилання з'являється двома способами: його видає диспетчер з кабінету (запасний спосіб) або водій
    входить сам на /driver за номером телефону й кодом з SMS (fleet/login.py). Саме посилання не зберігаємо —
    лише його відбиток (SHA-256): навіть із копією бази посилання не відновити.

    У водія один діючий доступ: новий вхід (новий код чи нове посилання) закриває попередній. Так загублений
    телефон втрачає доступ, щойно водій увійде з нового.
    """

    class Method(models.TextChoices):
        LINK = "link", "посилання від диспетчера"
        SMS = "sms", "код з SMS"

    driver = models.OneToOneField(Driver, on_delete=models.CASCADE, related_name="app_access", verbose_name="водій")
    token_hash = models.CharField("відбиток посилання", max_length=64, unique=True, editable=False)
    is_active = models.BooleanField("діє", default=True)
    method = models.CharField("як увійшов", max_length=4, choices=Method.choices, default=Method.LINK)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто створив",
    )
    last_seen_at = models.DateTimeField("востаннє заходив", null=True, blank=True)
    # Вхід за SMS діє 30 днів від останнього відвідування (продовжується сам). Посилання диспетчера — без строку.
    expires_at = models.DateTimeField("діє до", null=True, blank=True)

    class Meta:
        verbose_name = "доступ водія до застосунку"
        verbose_name_plural = "доступи водіїв до застосунку"

    def __str__(self):
        return f"{self.driver} — {'діє' if self.is_active else 'відкликано'}"

    @staticmethod
    def hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def session_length() -> datetime.timedelta:
        return datetime.timedelta(days=int(getattr(settings, "DRIVER_SESSION_DAYS", 30)))

    @classmethod
    def issue(cls, driver: Driver, user=None, method: str = "link") -> str:
        """Нове посилання для водія; попереднє перестає діяти. Повертає секретну частину посилання."""
        token = secrets.token_urlsafe(24)
        expires = timezone.now() + cls.session_length() if method == cls.Method.SMS else None
        cls.objects.update_or_create(
            driver=driver,
            defaults={"token_hash": cls.hash(token), "is_active": True, "created_by": user, "last_seen_at": None,
                      "created_at": timezone.now(),  # дата саме цього посилання, а не першого запрошення
                      "method": method, "expires_at": expires},
        )
        return token

    @classmethod
    def find(cls, token: str):
        if not token or len(token) > 64:
            return None
        return (
            cls.objects.select_related("driver__carrier")
            .filter(token_hash=cls.hash(token), is_active=True, driver__is_active=True)
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
            .first()
        )

    def touch(self) -> None:
        """Водій зайшов: запам'ятати час і продовжити вхід за SMS ще на 30 днів."""
        now = timezone.now()
        self.last_seen_at = now
        fields = ["last_seen_at"]
        if self.expires_at is not None:
            self.expires_at = now + self.session_length()
            fields.append("expires_at")
        self.save(update_fields=fields)


class DriverLoginCode(models.Model):
    """Код з SMS для входу водія (П-5). Зберігаємо лише відбиток коду (HMAC із секретом сервера).

    Запис створюється й для номера, якого немає в автопарку (driver порожній, SMS не надсилається): тоді
    відповіді сервера однакові, і за ними не з'ясувати, чи є людина водієм.
    """

    phone = models.CharField("телефон", max_length=13, db_index=True)
    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, null=True, blank=True, related_name="+",
                               verbose_name="водій")
    code_hash = models.CharField("відбиток коду", max_length=64, editable=False)
    attempts = models.PositiveSmallIntegerField("невдалих спроб", default=0)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    expires_at = models.DateTimeField("діє до")
    used_at = models.DateTimeField("використано", null=True, blank=True)

    class Meta:
        verbose_name = "код входу водія"
        verbose_name_plural = "коди входу водіїв"

    def __str__(self):
        return f"{self.phone} · {self.created_at:%d.%m.%Y %H:%M}"


# --- Документи ТЗ: автоматичні позначки, скарги на невідповідність, нагадування про строки ---------------
#
# Рішення 28.12.2026 («Документи на ТЗ»): перевірки без ШІ й без реєстрів МВС; скаргу подають замовник,
# відправник чи одержувач — вона йде оператору; перевізник бачить суть, але не автора. Логіка — fleet/doc_checks.py.

class FleetSubject(models.Model):
    """Чого стосується запис: рівно одного тягача, причепа або водія."""

    carrier = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+", verbose_name="перевізник")
    tractor = models.ForeignKey(Tractor, on_delete=models.CASCADE, null=True, blank=True, related_name="+",
                                verbose_name="тягач")
    trailer = models.ForeignKey(Trailer, on_delete=models.CASCADE, null=True, blank=True, related_name="+",
                                verbose_name="причіп")
    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, null=True, blank=True, related_name="+",
                               verbose_name="водій")

    class Meta:
        abstract = True

    @property
    def subject(self):
        return self.tractor or self.trailer or self.driver

    @property
    def subject_kind(self) -> str:
        return "tractor" if self.tractor_id else "trailer" if self.trailer_id else "driver"

    @property
    def subject_label(self) -> str:
        noun = {"tractor": "тягач", "trailer": "причіп", "driver": "водій"}[self.subject_kind]
        return f"{noun} {self.subject}"

    def set_subject(self, obj) -> None:
        self.tractor = obj if isinstance(obj, Tractor) else None
        self.trailer = obj if isinstance(obj, Trailer) else None
        self.driver = obj if isinstance(obj, Driver) else None
        self.carrier_id = obj.carrier_id


def _one_subject(name: str) -> models.CheckConstraint:
    one = lambda f: Q(**{f"{f}__isnull": False}) & Q(**{f"{o}__isnull": True for o in ("tractor", "trailer", "driver") if o != f})  # noqa: E731
    return models.CheckConstraint(condition=one("tractor") | one("trailer") | one("driver"), name=name)


class Decision(models.TextChoices):
    """Рішення оператора за позначкою чи скаргою."""
    CONFIRMED = "confirmed", "Підтверджено"
    REJECTED = "rejected", "Відхилено"
    BLOCKED = "blocked", "Підтверджено, ТЗ заблоковано"


class FleetFlag(FleetSubject):
    """Автоматична позначка за документами ТЗ чи водія («потребує уваги оператора»).

    Перевірка (fleet/doc_checks.py) запускається при збереженні й щодня. Поки умова діє — позначка відкрита;
    зникла умова (перевізник виправив) — позначка закривається сама (resolved_at). Рішення оператора
    «відхилено» (хибна позначка) не дає перевірці створити її знову, доки умова та сама."""

    class Code(models.TextChoices):
        DUP_VIN = "dup_vin", "Той самий VIN в іншому записі"
        DUP_PLATE = "dup_plate", "Той самий держномер в іншому записі"
        DUP_REG_CERT = "dup_reg_cert", "Те саме свідоцтво про реєстрацію в іншому записі"
        VIN_FORMAT = "vin_format", "VIN має неправильний формат"
        VIN_CHECK_DIGIT = "vin_check_digit", "Контрольна цифра VIN не збігається"
        OWNERSHIP_NO_DATE = "ownership_no_date", "Не вказано строк лізингу чи оренди"
        OWNERSHIP_EXPIRING = "ownership_expiring", "Строк права користування спливає"
        OWNERSHIP_EXPIRED = "ownership_expired", "Строк права користування сплив"
        LICENSE_EXPIRING = "license_expiring", "Посвідчення водія спливає"
        LICENSE_EXPIRED = "license_expired", "Посвідчення водія прострочене"
        MEDICAL_EXPIRED = "medical_expired", "Медична довідка прострочена"
        AI_REMARK = "ai_remark", "Зауваження ШІ до скану"

    class Level(models.TextChoices):
        INFO = "info", "Попередження"        # не в черзі оператора (напр. контрольна цифра європейського VIN)
        WARNING = "warning", "Потребує уваги"  # спливає строк
        PROBLEM = "problem", "Проблема"        # сплив, дубль, неправильний формат — «є зауваження» для замовників

    code = models.CharField("перевірка", max_length=20, choices=Code.choices)
    level = models.CharField("рівень", max_length=8, choices=Level.choices)
    text = models.CharField("подробиці (для оператора)", max_length=400)
    carrier_text = models.CharField("що бачить перевізник", max_length=300)
    created_at = models.DateTimeField("виявлено", auto_now_add=True)
    checked_at = models.DateTimeField("востаннє підтверджено перевіркою", auto_now=True)
    resolved_at = models.DateTimeField("знято (умова зникла)", null=True, blank=True)
    decision = models.CharField("рішення оператора", max_length=10, choices=Decision.choices, blank=True)
    decision_note = models.CharField("коментар оператора", max_length=300, blank=True)
    decided_at = models.DateTimeField("коли вирішено", null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто вирішив")

    class Meta:
        verbose_name = "позначка документів ТЗ"
        verbose_name_plural = "документи ТЗ: автоматичні позначки"
        ordering = ["-created_at"]
        constraints = [
            _one_subject("fleetflag_one_subject"),
            # Одна відкрита позначка певного виду на запис
            models.UniqueConstraint(fields=["tractor", "code"], condition=Q(resolved_at__isnull=True),
                                    name="fleetflag_open_tractor"),
            models.UniqueConstraint(fields=["trailer", "code"], condition=Q(resolved_at__isnull=True),
                                    name="fleetflag_open_trailer"),
            models.UniqueConstraint(fields=["driver", "code"], condition=Q(resolved_at__isnull=True),
                                    name="fleetflag_open_driver"),
        ]

    def __str__(self):
        return f"{self.get_code_display()}: {self.subject_label}"


class FleetComplaint(FleetSubject):
    """Скарга «Повідомити про невідповідність» документів ТЗ чи водія.

    Подають замовник, вантажовідправник чи вантажоодержувач рейсу. Скарга йде оператору; перевізник бачить
    суть і може відповісти чи виправити документ, але не бачить, хто поскаржився. Рішення ухвалює оператор."""

    class Reason(models.TextChoices):
        PLATE = "plate", "Держномер не збігається з документами"
        VEHICLE = "vehicle", "Марка, модель чи VIN не збігаються з документами"
        EXPIRED = "expired", "Документи прострочені"
        NO_DOCS = "no_docs", "Водій не має документів на ТЗ"
        OWNERSHIP = "ownership", "Сумнів щодо права власності чи користування"
        LICENSE = "license", "Посвідчення водія не відповідає"
        OTHER = "other", "Інше"

    class State(models.TextChoices):
        OPEN = "open", "Нова"
        ANSWERED = "answered", "Перевізник відповів"
        CONFIRMED = "confirmed", "Підтверджено оператором"
        REJECTED = "rejected", "Відхилено оператором"
        BLOCKED = "blocked", "Підтверджено, ТЗ заблоковано"

    ACTIVE = (State.OPEN, State.ANSWERED)

    class Role(models.TextChoices):
        CUSTOMER = "customer", "Замовник"
        SHIPPER = "shipper", "Вантажовідправник"
        CONSIGNEE = "consignee", "Вантажоодержувач"

    trip = models.ForeignKey("trips.Trip", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                             verbose_name="рейс")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+", verbose_name="компанія автора")
    role = models.CharField("роль автора в рейсі", max_length=10, choices=Role.choices)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто повідомив")
    reason = models.CharField("причина", max_length=10, choices=Reason.choices)
    note = models.TextField("опис", blank=True)
    photo = models.FileField("фото", upload_to="fleet/complaints/%Y/%m/", blank=True)
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.OPEN, db_index=True)
    created_at = models.DateTimeField("коли", default=timezone.now)
    carrier_reply = models.TextField("відповідь перевізника", blank=True)
    replied_at = models.DateTimeField("коли відповів перевізник", null=True, blank=True)
    replied_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто відповів")
    decision_note = models.CharField("коментар оператора", max_length=300, blank=True)
    decided_at = models.DateTimeField("коли вирішено", null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто вирішив")

    class Meta:
        verbose_name = "скарга на документи ТЗ"
        verbose_name_plural = "документи ТЗ: скарги на невідповідність"
        ordering = ["-created_at"]
        constraints = [
            _one_subject("fleetcomplaint_one_subject"),
            # Захист від зловживань: одна відкрита скарга компанії на той самий тягач, причіп чи водія
            *[models.UniqueConstraint(fields=["company", f], condition=Q(state__in=["open", "answered"]),
                                      name=f"fleetcomplaint_open_{f}") for f in ("tractor", "trailer", "driver")],
        ]

    @property
    def is_active(self) -> bool:
        return self.state in self.ACTIVE

    def __str__(self):
        return f"Скарга: {self.subject_label} — {self.get_reason_display().lower()}"


class DocReminder(models.Model):
    """Надіслане перевізнику нагадування «документ спливає за N днів» (розрив 13) — щоб не повторювати.

    Ключ — запис і документ («tractor:5:ownership»); новий строк (документ продовжено) — нові нагадування."""

    key = models.CharField("документ", max_length=40)
    valid_to = models.DateField("строк документа")
    days = models.SmallIntegerField("за скільки днів", help_text="0 — документ уже сплив")
    sent_at = models.DateTimeField("надіслано", auto_now_add=True)

    class Meta:
        verbose_name = "нагадування про строк документа"
        verbose_name_plural = "нагадування про строки документів"
        constraints = [models.UniqueConstraint(fields=["key", "valid_to", "days"], name="docreminder_once")]

    def __str__(self):
        return f"{self.key} до {self.valid_to:%d.%m.%Y} — за {self.days} дн."


class AttentionQueue(FleetFlag):
    """Сторінка адмінки «Черга оператора: потребує уваги» (fleet/admin.py) — без власної таблиці."""

    class Meta:
        proxy = True
        verbose_name = "черга оператора"
        verbose_name_plural = "⚑ Черга оператора: потребує уваги"
