"""Резерв оплати рейсу (ескроу). Поки банку немає, резерв фіксується кнопкою-імітацією."""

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
