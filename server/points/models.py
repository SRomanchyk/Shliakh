"""Точки завантаження й вивантаження (В-1, О-1).

Реєструються заздалегідь компанією-власником (вантажовідправником чи
вантажоодержувачем). У замовленні їх обирають зі списку.
Координати поки — звичайні числа; на кроці трекінгу перейдемо на PostGIS.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from companies.models import Company

# Межі України з невеликим запасом: захист від переплутаних широти й довготи
LAT_MIN, LAT_MAX = Decimal("44.0"), Decimal("52.6")
LNG_MIN, LNG_MAX = Decimal("22.0"), Decimal("40.4")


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

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name="points", verbose_name="компанія-власник",
        limit_choices_to=Q(is_shipper=True) | Q(is_consignee=True),
    )
    name = models.CharField("назва", max_length=200, help_text="Як її знають водії, напр. «Тік №2, с. Мачухи»")
    kind = models.CharField("тип", max_length=12, choices=Kind.choices)
    use = models.CharField("призначення", max_length=10, choices=Use.choices)
    address = models.CharField("адреса", max_length=300)
    lat = models.DecimalField(
        "широта", max_digits=9, decimal_places=6,
        validators=[MinValueValidator(LAT_MIN), MaxValueValidator(LAT_MAX)],
    )
    lng = models.DecimalField(
        "довгота", max_digits=9, decimal_places=6,
        validators=[MinValueValidator(LNG_MIN), MaxValueValidator(LNG_MAX)],
    )
    entrance_note = models.CharField(
        "як заїхати", max_length=300, blank=True, help_text="В'їзд, КПП, де чекати черги"
    )
    hours = models.CharField("години роботи", max_length=200, help_text="Напр. 08:00–20:00, у сезон цілодобово")
    ramps = models.PositiveSmallIntegerField("рамп / постів", default=1)
    has_scales = models.BooleanField("є автомобільні ваги", default=True)
    scales_max_t = models.PositiveSmallIntegerField("ваги до, т", null=True, blank=True)
    contact_name = models.CharField("контактна особа", max_length=150)
    contact_phone = models.CharField("телефон", max_length=20)
    queue_required = models.BooleanField("запис у чергу обов'язковий", default=False)
    is_active = models.BooleanField("працює", default=True)
    created_at = models.DateTimeField("додано", auto_now_add=True)
    updated_at = models.DateTimeField("змінено", auto_now=True)

    class Meta:
        verbose_name = "точка завантаження / вивантаження"
        verbose_name_plural = "точки завантаження й вивантаження"
        ordering = ["company__name", "name"]

    def clean(self):
        super().clean()
        if not self.company_id:
            return
        c = self.company
        if self.use in (self.Use.LOADING, self.Use.BOTH) and not c.is_shipper:
            raise ValidationError(
                {"use": f"Завантаження можливе лише в точці вантажовідправника, а {c} не має цієї ролі."}
            )
        if self.use in (self.Use.UNLOADING, self.Use.BOTH) and not c.is_consignee:
            raise ValidationError(
                {"use": f"Вивантаження можливе лише в точці вантажоодержувача, а {c} не має цієї ролі."}
            )
        if self.has_scales is False and self.scales_max_t:
            self.scales_max_t = None

    @property
    def for_loading(self) -> bool:
        return self.use in (self.Use.LOADING, self.Use.BOTH)

    @property
    def for_unloading(self) -> bool:
        return self.use in (self.Use.UNLOADING, self.Use.BOTH)

    def __str__(self):
        return self.name
