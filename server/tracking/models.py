"""Трекінг (крок 6): GPS-точки рейсу, ETA і публічне посилання П-6.

Окремий модуль, щоб пізніше перенести точки в PostGIS/TimescaleDB, не чіпаючи рейси.
Геолокацію показуємо лише від виїзду на рейс до вивантаження — це захищає водія.
"""

import datetime
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from trips.models import Trip

# Рейс завершено: посилання на трекінг гасне через кілька днів після цього (рішення 28.12.2026)
CLOSED_STATUSES = [Trip.Status.DELIVERED, Trip.Status.CANCELLED, Trip.Status.DISPUTE]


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

    def closed_at(self):
        """Коли рейс завершився для трекінгу: доставка (або спір після доставки) чи скасування.
        Рейс ще триває — None. Для скасованого рейсу окремого часу немає — беремо останню зміну статусу."""
        trip = self.trip
        if trip.status not in CLOSED_STATUSES:
            return None
        if trip.delivered_at:
            return trip.delivered_at
        last = trip.events.filter(kind="status").order_by("-at").values_list("at", flat=True).first()
        return last or self.created_at

    def expires_at(self):
        """Посилання діє ще TRACKING_LINK_DAYS_AFTER_CLOSE днів (за замовчуванням 3) після завершення рейсу."""
        closed = self.closed_at()
        if closed is None:
            return None
        return closed + datetime.timedelta(days=int(getattr(settings, "TRACKING_LINK_DAYS_AFTER_CLOSE", 3)))

    def is_expired(self, now=None) -> bool:
        expires = self.expires_at()
        return expires is not None and (now or timezone.now()) >= expires
