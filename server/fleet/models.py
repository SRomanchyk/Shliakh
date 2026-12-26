"""Автопарк перевізника (А-1 … А-4).

Тягач, причіп і водій реєструються окремо. Хто їде на тягачі й який причіп
до нього зчеплено, задають прив'язки з періодами «з … по …» (дати включно;
порожнє «по» означає, що прив'язка діє досі).
"""

import datetime
import hashlib
import secrets
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Q

from companies.models import Company

from .validators import (
    normalize_plate,
    parse_categories,
    scan_validator,
    validate_categories,
    validate_plate,
    validate_vin,
)

CARRIERS = {"is_carrier": True}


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
        GRAIN = "grain", "Зерновоз"
        TENT = "tent", "Тент"
        REEFER = "reefer", "Рефрижератор"
        TANK = "tank", "Цистерна"
        FLATBED = "flatbed", "Бортовий"

    kind = models.CharField("вид", max_length=10, choices=Kind.choices, default=Kind.SEMI)
    body = models.CharField("тип кузова", max_length=10, choices=Body.choices)
    capacity_t = models.DecimalField(
        "вантажопідйомність, т", max_digits=5, decimal_places=2,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )
    volume_m3 = models.DecimalField("об'єм, м³", max_digits=5, decimal_places=1, null=True, blank=True)
    vin = models.CharField("VIN / заводський номер", max_length=30, blank=True)

    class Meta(Vehicle.Meta):
        verbose_name = "причіп"
        verbose_name_plural = "причепи"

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

    @property
    def categories(self) -> list[str]:
        return parse_categories(self.license_categories)

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.last_name, self.first_name, self.middle_name) if p)

    def __str__(self):
        return f"{self.last_name} {self.first_name}"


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
    """Доступ водія до мобільної сторінки (Д-1…Д-4) за особистим посиланням-запрошенням.

    Вхід за кодом з SMS підключимо пізніше. Саме посилання не зберігаємо — лише його відбиток (SHA-256):
    навіть із копією бази посилання не відновити. Перевізник бачить посилання один раз, при створенні.
    """

    driver = models.OneToOneField(Driver, on_delete=models.CASCADE, related_name="app_access", verbose_name="водій")
    token_hash = models.CharField("відбиток посилання", max_length=64, unique=True, editable=False)
    is_active = models.BooleanField("діє", default=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто створив",
    )
    last_seen_at = models.DateTimeField("востаннє заходив", null=True, blank=True)

    class Meta:
        verbose_name = "доступ водія до застосунку"
        verbose_name_plural = "доступи водіїв до застосунку"

    def __str__(self):
        return f"{self.driver} — {'діє' if self.is_active else 'відкликано'}"

    @staticmethod
    def hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def issue(cls, driver: Driver, user=None) -> str:
        """Нове посилання для водія; попереднє перестає діяти. Повертає секретну частину посилання."""
        token = secrets.token_urlsafe(24)
        cls.objects.update_or_create(
            driver=driver,
            defaults={"token_hash": cls.hash(token), "is_active": True, "created_by": user, "last_seen_at": None},
        )
        return token

    @classmethod
    def find(cls, token: str):
        if not token or len(token) > 64:
            return None
        return (
            cls.objects.select_related("driver__carrier")
            .filter(token_hash=cls.hash(token), is_active=True, driver__is_active=True)
            .first()
        )
