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


class Vehicle(models.Model):
    """Спільне для тягача й причепа: номер, техпаспорт і право власності."""

    carrier = models.ForeignKey(
        Company, on_delete=models.PROTECT, limit_choices_to=CARRIERS, verbose_name="перевізник"
    )
    make_model = models.CharField("марка й модель", max_length=100)
    plate = models.CharField(
        "держномер", max_length=12, unique=True, validators=[validate_plate],
        help_text="Можна вводити кирилицею чи латиницею, з пробілами чи без",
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

    class Meta:
        abstract = True
        ordering = ["carrier__name", "plate"]

    def clean(self):
        super().clean()
        self.plate = normalize_plate(self.plate)
        if self.ownership != Ownership.OWN and not self.ownership_doc:
            raise ValidationError(
                {"ownership_doc": "Для лізингу чи оренди вкажіть договір."}
            )

    def __str__(self):
        return f"{self.plate} {self.make_model}"


class Tractor(Vehicle):
    """Тягач (А-1). Тип кузова визначає причіп, а не тягач."""

    vin = models.CharField("VIN", max_length=17, unique=True, validators=[validate_vin])

    class Meta(Vehicle.Meta):
        verbose_name = "тягач"
        verbose_name_plural = "тягачі"

    def clean(self):
        super().clean()
        self.vin = (self.vin or "").upper()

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


class Driver(models.Model):
    """Водій перевізника (А-3). Доступ до мобільної сторінки — DriverAccess."""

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
