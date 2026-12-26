"""Трекінг (крок 6): GPS-точки рейсу, ETA і публічне посилання П-6.

Окремий модуль, щоб пізніше перенести точки в PostGIS/TimescaleDB, не чіпаючи рейси.
Геолокацію показуємо лише від виїзду на рейс до вивантаження — це захищає водія.
"""

import secrets

from django.db import models

from trips.models import Trip


class Position(models.Model):
    class Source(models.TextChoices):
        APP = "app", "Застосунок водія"
        TRACKER = "tracker", "GPS-трекер"
        DEMO = "demo", "Демо"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="positions", verbose_name="рейс")
    at = models.DateTimeField("час")
    lat = models.DecimalField("широта", max_digits=9, decimal_places=6)
    lng = models.DecimalField("довгота", max_digits=9, decimal_places=6)
    speed_kmh = models.PositiveSmallIntegerField("швидкість, км/год", null=True, blank=True)
    source = models.CharField("джерело", max_length=10, choices=Source.choices, default=Source.APP)

    class Meta:
        verbose_name = "GPS-точка"
        verbose_name_plural = "GPS-точки"
        ordering = ["trip", "at"]
        indexes = [models.Index(fields=["trip", "-at"], name="position_trip_latest")]

    def __str__(self):
        return f"{self.trip} {self.at:%d.%m %H:%M} ({self.lat}, {self.lng})"


def new_token() -> str:
    return secrets.token_urlsafe(16)


class ShareLink(models.Model):
    """Посилання на трекінг рейсу для стороннього складу чи диспетчера (П-6)."""

    trip = models.OneToOneField(Trip, on_delete=models.CASCADE, related_name="share_link", verbose_name="рейс")
    token = models.CharField("код посилання", max_length=40, unique=True, default=new_token, editable=False)
    created_at = models.DateTimeField("створено", auto_now_add=True)

    class Meta:
        verbose_name = "посилання на трекінг"
        verbose_name_plural = "посилання на трекінг"

    def __str__(self):
        return f"/t/{self.token}/"

    @property
    def path(self) -> str:
        return f"/t/{self.token}/"
