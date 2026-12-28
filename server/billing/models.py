"""Резерв оплати рейсу (ескроу; поки банку немає — кнопка-імітація) і рахунки за рейсом."""

from decimal import Decimal

from django.conf import settings
from django.db import models

from trips.models import Trip


class TripPayment(models.Model):
    trip = models.OneToOneField(Trip, on_delete=models.CASCADE, related_name="payment", verbose_name="рейс")
    commission_percent = models.DecimalField("комісія платформи, %", max_digits=5, decimal_places=2)
    reserved_amount = models.DecimalField("зарезервовано, грн", max_digits=12, decimal_places=2)
    reserved_at = models.DateTimeField("зарезервовано", auto_now_add=True)
    reserved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто зарезервував",
    )

    class Meta:
        verbose_name = "резерв оплати"
        verbose_name_plural = "резерви оплати"
        ordering = ["-reserved_at"]

    def __str__(self):
        return f"Резерв {self.trip.ttn_number}: {self.reserved_amount} грн"


class Invoice(models.Model):
    """Рахунок за рейсом. Два види: на фрахт (від перевізника замовнику) і на комісію платформи
    (від платформи замовнику). Виставляється, коли рейс доставлено й відома фактична вага.

    Рахунок на фрахт має другий рядок — простій понад норму (поля idle_*), якщо він оплачується;
    комісія платформи на простій не нараховується.

    Номер — послідовний у межах виставника й календарного року; разом із датою й сумами
    фіксується при створенні й більше не змінюється. Реквізити сторін беруться з профілів
    компаній (і налаштувань платформи) на момент друку.
    """

    class Kind(models.TextChoices):
        FREIGHT = "freight", "Рахунок на фрахт"
        COMMISSION = "commission", "Рахунок на комісію платформи"

    kind = models.CharField("вид", max_length=10, choices=Kind.choices)
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="invoices", verbose_name="рейс")
    issuer = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, null=True, blank=True, related_name="invoices_issued",
        verbose_name="виставник", help_text="Порожньо — платформа (рахунок на комісію)",
    )
    payer = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="invoices_to_pay", verbose_name="платник",
    )
    year = models.PositiveSmallIntegerField("рік", editable=False)
    seq = models.PositiveIntegerField("№ за рік", editable=False)
    number = models.CharField("№ рахунку", max_length=20, editable=False)
    date = models.DateField("дата", editable=False)
    description = models.CharField("найменування послуги", max_length=500, editable=False)
    quantity = models.DecimalField("кількість", max_digits=10, decimal_places=3, editable=False)
    unit = models.CharField("од.", max_length=10, editable=False)
    price = models.DecimalField("ціна, грн", max_digits=12, decimal_places=2, editable=False)
    # Другий рядок рахунку на фрахт — оплата простою понад норму (години × ставка з замовлення).
    # 0 — простою немає або він не оплачується; тоді рахунок має один рядок.
    idle_description = models.CharField("рядок 2: найменування (простій)", max_length=300, blank=True,
                                        editable=False)
    idle_hours = models.DecimalField("рядок 2: простій, год", max_digits=7, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    idle_price = models.DecimalField("рядок 2: ставка простою, грн/год", max_digits=10, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    idle_total = models.DecimalField("рядок 2: сума простою, грн", max_digits=12, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    total = models.DecimalField("разом до сплати, грн", max_digits=12, decimal_places=2, editable=False)
    vat = models.DecimalField("у т. ч. ПДВ, грн", max_digits=12, decimal_places=2, editable=False,
                              help_text="0 — виставник не платник ПДВ")
    vat_payer = models.BooleanField("виставник — платник ПДВ", editable=False)
    created_at = models.DateTimeField("створено", auto_now_add=True)

    class Meta:
        verbose_name = "рахунок"
        verbose_name_plural = "рахунки"
        ordering = ["-year", "-seq"]
        constraints = [
            models.UniqueConstraint(fields=["trip", "kind"], name="invoice_one_per_trip_kind"),
            models.UniqueConstraint(fields=["issuer", "year", "seq"], condition=models.Q(issuer__isnull=False),
                                    name="invoice_seq_per_issuer_year"),
            models.UniqueConstraint(fields=["year", "seq"], condition=models.Q(issuer__isnull=True),
                                    name="invoice_seq_platform_year"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} № {self.number} від {self.date:%d.%m.%Y}"
