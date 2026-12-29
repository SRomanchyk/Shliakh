"""Електронна черга й слоти на точках завантаження й вивантаження (хвиля 2, задачі 2.2–2.5;
docs/exception-processes.md, розділ 1).

Два потоки черги (рішення Сергія 29.12.2026): точка одна (одна адреса — один склад), але черга в неї
окремо для двох потоків — «Приймання» (машини на вивантаження) і «Відвантаження» (машини під
завантаження). Млин приймає зерно й відвантажує борошно — це різні черги зі своїм графіком, пропускною
здатністю, режимом і зупинкою. Котрі потоки в точки є — визначає її призначення (Point.use): порт лише
приймає, тік лише відвантажує, елеватор і млин — обидва.

- PointQueueSettings («потік черги точки») — налаштування одного потоку: графік (порожній — як графік
  роботи точки), машин на годину, режим (без черги / жива / слоти), обов'язковість запису, допуск
  запізнення, зупинка приймання («зламалися ваги»).
- Visit («машина на точці») — один на рейс і бік: слот, прибуття, номер у черзі, виклик на заїзд,
  обслуговування, «не з'явився». Бік рейсу визначає потік точки: завантаження → «Відвантаження»,
  вивантаження → «Приймання». Слоти, місткість, черговість і таймери рахуються в межах свого потоку.

Стани змінюють лише функції queues/services.py; записи журналу черги (виклик, перенесення, «не з'явився»)
пишуться ще й у журнал рейсу (TripEvent «Примітка»), щоб докази для простою були в одному місці.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from points.models import Point, schedule_text, validate_schedule
from trips.models import Trip

DEFAULT_LATE_TOLERANCE_MIN = 30


class PointQueueSettings(models.Model):
    """Потік черги точки: «Приймання» чи «Відвантаження» (два потоки черги)."""

    class Flow(models.TextChoices):
        # значення — як бік рейсу у Visit.Side: машина на завантаження стає в потік «Відвантаження»
        LOADING = "loading", "Відвантаження"
        UNLOADING = "unloading", "Приймання"

    point = models.ForeignKey(Point, on_delete=models.CASCADE, related_name="queue_flows", verbose_name="точка")
    side = models.CharField("потік", max_length=10, choices=Flow.choices,
                            help_text="Приймання — машини на вивантаження; відвантаження — машини під завантаження")
    schedule = models.JSONField(
        "графік потоку", default=dict, blank=True, validators=[validate_schedule],
        help_text='Порожньо — як графік роботи точки. Формат той самий: {"mon": [["08:00", "20:00"]], ...}',
    )
    throughput_per_hour = models.PositiveSmallIntegerField(
        "машин на годину", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(200)],
        help_text="Скільки машин потік обслуговує за годину: місткість слоту й орієнтовне очікування",
    )
    queue_mode = models.CharField("режим черги", max_length=8, choices=Point.QueueMode.choices,
                                  default=Point.QueueMode.NONE)
    queue_required = models.BooleanField(
        "запис обов'язковий", default=False,
        help_text="Для режиму «Запис на час»: рейс без слоту не призначається; машина без запису стає "
                  "в живу чергу, простій їй — від виклику на заїзд",
    )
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
        verbose_name = "потік черги точки"
        verbose_name_plural = "потоки черги точок"
        ordering = ["point", "side"]
        constraints = [
            models.UniqueConstraint(fields=["point", "side"], name="queue_flow_one_per_side"),
        ]

    def __str__(self):
        return f"{self.point}: {self.get_side_display().lower()}"

    @property
    def is_paused(self) -> bool:
        return self.paused_at is not None

    @property
    def enabled(self) -> bool:
        """Потік є в точці за її призначенням (порт лише приймає — відвантаження вимкнено)."""
        return self.point.for_loading if self.side == self.Flow.LOADING else self.point.for_unloading

    @property
    def effective_schedule(self) -> dict:
        """Графік потоку; не задано — графік роботи точки; і його немає — цілодобово ({})."""
        return self.schedule or self.point.schedule or {}

    @property
    def hours(self) -> str:
        if self.schedule:
            return schedule_text(self.schedule)
        return self.point.hours or schedule_text(self.point.schedule) or "цілодобово"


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
    idle_from_call = models.BooleanField(
        "простій від виклику", default=False,
        help_text="Запізнився понад допуск або приїхав без запису в потік з обов'язковим записом: простій "
                  "рахується від виклику на заїзд, а не від прибуття (таблиця 1.5). Ставиться при прибутті",
    )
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
