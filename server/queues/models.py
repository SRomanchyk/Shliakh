"""Електронна черга й слоти на точках завантаження й вивантаження (хвиля 2, задачі 2.2–2.5;
docs/exception-processes.md, розділ 1).

Графік точки, режим черги й пропускна здатність живуть у самій точці (points.Point: schedule, queue_mode,
throughput_per_hour, queue_required). Тут — те, що відбувається з конкретною машиною на точці:

- Visit («машина на точці») — один на рейс і бік (завантаження / вивантаження): слот, прибуття, номер у
  черзі, виклик на заїзд, обслуговування, «не з'явився». Окремого статусу рейсу не треба: усе це —
  усередині «Заплановано / Завантаження» чи «В дорозі / Розвантаження».
- PointQueueSettings — налаштування черги точки, яких немає в довіднику: допуск запізнення і зупинка
  приймання («зламалися ваги»).

Стани змінюють лише функції queues/services.py; записи журналу черги (виклик, перенесення, «не з'явився»)
пишуться ще й у журнал рейсу (TripEvent «Примітка»), щоб докази для простою були в одному місці.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models import Q

from points.models import Point
from trips.models import Trip

DEFAULT_LATE_TOLERANCE_MIN = 30


class PointQueueSettings(models.Model):
    point = models.OneToOneField(Point, on_delete=models.CASCADE, related_name="queue_settings",
                                 verbose_name="точка")
    late_tolerance_min = models.PositiveSmallIntegerField(
        "допуск запізнення, хв", default=DEFAULT_LATE_TOLERANCE_MIN, validators=[MaxValueValidator(240)],
        help_text="Скільки хвилин після кінця слоту машину ще приймають за записом. Пізніше — слот згорає "
                  "(«не з'явився»), машина стає в живу чергу",
    )
    paused_at = models.DateTimeField("приймання зупинено", null=True, blank=True)
    pause_reason = models.CharField("чому зупинено", max_length=300, blank=True)
    paused_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name="+", verbose_name="хто зупинив")
    updated_at = models.DateTimeField("змінено", auto_now=True)

    class Meta:
        verbose_name = "налаштування черги точки"
        verbose_name_plural = "налаштування черги точок"

    def __str__(self):
        return f"Черга: {self.point}"

    @property
    def is_paused(self) -> bool:
        return self.paused_at is not None


class Visit(models.Model):
    """Машина рейсу на точці: від бронювання слоту до виїзду."""

    class Side(models.TextChoices):
        LOADING = "loading", "Завантаження"
        UNLOADING = "unloading", "Вивантаження"

    class State(models.TextChoices):
        BOOKED = "booked", "Слот заброньовано"
        WAITING = "waiting", "У черзі"
        CALLED = "called", "Викликано на заїзд"
        SERVING = "serving", "На обслуговуванні"
        DONE = "done", "Завершено"
        NO_SHOW = "no_show", "Не з'явився"
        CANCELLED = "cancelled", "Скасовано"

    IN_QUEUE = [State.WAITING, State.CALLED]
    ON_SITE = [State.WAITING, State.CALLED, State.SERVING]
    OPEN = [State.BOOKED, State.WAITING, State.CALLED, State.SERVING]
    # Займають місце у слоті (місткість = пропускна здатність точки за годину)
    HOLDS_SLOT = [State.BOOKED, State.WAITING, State.CALLED, State.SERVING, State.DONE]

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="queue_visits", verbose_name="рейс")
    side = models.CharField("бік", max_length=10, choices=Side.choices)
    point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="queue_visits", verbose_name="точка")
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.BOOKED)

    # Слот (лише точки в режимі «Запис на час»)
    slot_start = models.DateTimeField("слот з", null=True, blank=True)
    slot_end = models.DateTimeField("слот до", null=True, blank=True)
    slot_confirmed = models.BooleanField(
        "слот підтверджено", default=True,
        help_text="Ні — слот вивантаження система запропонувала сама після завантаження; диспетчер "
                  "підтверджує одним натиском або обирає інший",
    )
    booked_at = models.DateTimeField("заброньовано", null=True, blank=True)
    booked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name="+", verbose_name="хто забронював")
    original_slot_start = models.DateTimeField(
        "первинний слот", null=True, blank=True,
        help_text="Точка перенесла слот менш ніж за 12 год — простій рахується від первинного слоту",
    )

    # На точці
    arrived_at = models.DateTimeField("прибув", null=True, blank=True)
    queued_at = models.DateTimeField(
        "місце в черзі з", null=True, blank=True,
        help_text="За цим часом іде черговість: прибуття (раніше слоту — початок слоту); після пропуску — "
                  "час пропуску (кінець черги)",
    )
    late = models.BooleanField("запізнився понад допуск", default=False)
    unbooked = models.BooleanField("приїхав без запису", default=False)
    distance_m = models.PositiveIntegerField("відстань від точки при прибутті, м", null=True, blank=True)
    far = models.BooleanField("далеко від точки", default=False,
                              help_text="Водій натиснув «Я на місці» далі ніж за 2 км від точки")
    called_at = models.DateTimeField("викликано на заїзд", null=True, blank=True)
    called_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name="+", verbose_name="хто викликав")
    call_note = models.CharField("куди заїжджати", max_length=200, blank=True)
    skipped = models.PositiveSmallIntegerField("пропущено разів", default=0)
    serving_at = models.DateTimeField("на обслуговуванні з", null=True, blank=True)
    done_at = models.DateTimeField("завершено", null=True, blank=True)
    no_show_at = models.DateTimeField("не з'явився", null=True, blank=True)

    # Сповіщення таймерів — кожне лише раз
    reminder_at = models.DateTimeField("нагадування надіслано", null=True, blank=True)
    late_warned_at = models.DateTimeField("попередження про запізнення", null=True, blank=True)
    idle_notified_at = models.DateTimeField("сповіщення про простій", null=True, blank=True)

    created_at = models.DateTimeField("створено", auto_now_add=True)

    class Meta:
        verbose_name = "машина на точці (черга)"
        verbose_name_plural = "черга на точках"
        ordering = ["point", "queued_at", "slot_start", "id"]
        constraints = [
            models.UniqueConstraint(fields=["trip", "side"], condition=~Q(state="cancelled"),
                                    name="queue_visit_one_per_side"),
        ]
        indexes = [
            models.Index(fields=["point", "state"], name="queue_visit_point_state"),
            models.Index(fields=["point", "slot_start"], name="queue_visit_point_slot"),
        ]

    def __str__(self):
        return f"{self.trip} — {self.get_side_display().lower()}: {self.get_state_display().lower()}"

    @property
    def has_slot(self) -> bool:
        return self.slot_start is not None
