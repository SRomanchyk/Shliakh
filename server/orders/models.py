"""Замовлення, пропозиції перевізників і розподіл обсягу (З-1 … З-3, Р-1, Р-2).

Замовлення — це обсяг («300 т кукурудзи з точки А в точку Б»). Його ділять між
перевізниками (8 рейсів одному, 4 іншому); кожна частина — окремий договір-заявка.
Рейси (= ТТН) з'являються на наступному кроці, коли перевізник призначає машини.
"""

import math
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Max, Q, Sum
from django.utils import timezone

from companies.models import Company
from fleet.models import BodyType, Trailer, body_choices, require_active
from points.models import Point


def num(value) -> str:
    """Число без зайвих нулів: 300.00 → 300, 25.50 → 25.5."""
    return f"{Decimal(value).normalize():f}" if value is not None else ""


class Counter(models.Model):
    """Лічильник номерів без гонок (хвиля 5): рядок блокується (select_for_update) до кінця транзакції,
    тож паралельні запити чекають один на одного; відкат транзакції відкочує й лічильник — номери без пропусків."""

    key = models.CharField("лічильник", max_length=40, unique=True)
    value = models.PositiveBigIntegerField("останній номер", default=0)

    class Meta:
        verbose_name = "лічильник номерів"
        verbose_name_plural = "лічильники номерів"

    def __str__(self):
        return f"{self.key}: {self.value}"

    @classmethod
    def next(cls, key: str, floor: int = 1) -> int:
        """Наступний номер, не менший за floor. Викликати в транзакції, що зберігає документ із цим номером."""
        with transaction.atomic():
            cls.objects.get_or_create(key=key)
            counter = cls.objects.select_for_update().get(key=key)
            counter.value = max(counter.value + 1, floor)
            counter.save(update_fields=["value"])
            return counter.value


class VatRate(models.TextChoices):
    """Ставка ПДВ вантажу (рішення 30.12.2026, хвиля 5): для граф ТТН «ціна без ПДВ», «у т.ч. ПДВ».
    Зернові й олійні — 14 %, продукти — 20 %. Точний перелік звірити з бухгалтером."""

    R20 = "20", "20 %"
    R14 = "14", "14 %"
    R7 = "7", "7 %"
    R0 = "0", "0 %"
    NONE = "none", "без ПДВ"


class CargoType(models.Model):
    """Довідник вантажів (ОП-4)."""

    name = models.CharField("назва", max_length=100, unique=True)
    needs_temperature = models.BooleanField("потрібен температурний режим", default=False)
    default_body = models.CharField(
        "типовий кузов", max_length=10, choices=body_choices, default=Trailer.Body.GRAIN
    )
    # Компенсації (задача 2.7): норма убутку за замовчуванням для нових замовлень (ПС-11) і чи
    # обов'язкова ціна вантажу (ПС-13 — для зерна й олійних, без неї компенсацію недостачі не порахувати).
    # 0,5 % — налаштування платформи, а не юридична норма (питання юристу 68, страховику 19).
    natural_loss_percent = models.DecimalField(
        "норма природного убутку за замовчуванням, %", max_digits=5, decimal_places=3, default=Decimal("0.5"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("5"))],
    )
    price_required = models.BooleanField(
        "ціна вантажу обов'язкова", default=False,
        help_text="Без ціни вантажу замовлення не опублікувати: потрібна для компенсації недостачі",
    )
    # Ставка ПДВ за замовчуванням для нових замовлень (хвиля 5); замовник може змінити в замовленні.
    vat_rate = models.CharField("ставка ПДВ за замовчуванням", max_length=4, choices=VatRate.choices,
                                default=VatRate.R20)

    class Meta:
        verbose_name = "вид вантажу"
        verbose_name_plural = "довідник вантажів"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Order(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Чернетка"
        PUBLISHED = "published", "Чекає пропозицій"
        CONTRACTING = "contracting", "Підпис договорів"
        IN_PROGRESS = "in_progress", "Виконується"
        COMPLETED = "completed", "Виконано"
        CANCELLED = "cancelled", "Скасовано"

    CLOSED = (Status.COMPLETED, Status.CANCELLED)

    class RateUnit(models.TextChoices):
        PER_T = "per_t", "за тонну"
        PER_TRIP = "per_trip", "за рейс"

    number = models.PositiveIntegerField("номер", unique=True, editable=False)
    status = models.CharField("статус", max_length=12, choices=Status.choices, default=Status.DRAFT)

    customer = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name="orders_as_customer",
        limit_choices_to={"is_customer": True}, verbose_name="замовник",
    )
    shipper = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name="orders_as_shipper",
        limit_choices_to={"is_shipper": True}, verbose_name="вантажовідправник",
    )
    consignee = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name="orders_as_consignee",
        limit_choices_to={"is_consignee": True}, verbose_name="вантажоодержувач",
    )
    loading_point = models.ForeignKey(
        Point, on_delete=models.PROTECT, related_name="orders_loading",
        limit_choices_to={"use__in": ["loading", "both"]}, verbose_name="пункт навантаження",
    )
    unloading_point = models.ForeignKey(
        Point, on_delete=models.PROTECT, related_name="orders_unloading",
        limit_choices_to={"use__in": ["unloading", "both"]}, verbose_name="пункт розвантаження",
    )

    cargo_type = models.ForeignKey(CargoType, on_delete=models.PROTECT, verbose_name="вид вантажу")
    cargo_name = models.CharField(
        "найменування вантажу", max_length=200, help_text="Як у ТТН, напр. «Кукурудза 3 клас, урожай 2026»"
    )
    cargo_price_per_t = models.DecimalField(
        "ціна вантажу за т з ПДВ, грн", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Потрібна для ТТН і страхування",
    )
    # Ставка ПДВ вантажу (хвиля 5): порожньо при створенні — підставляється з довідника вантажів.
    # Відправник — не платник ПДВ → у ТТН «без ПДВ» незалежно від ставки (див. ttn_vat_rate).
    vat_rate = models.CharField("ставка ПДВ вантажу", max_length=4, choices=VatRate.choices, blank=True,
                                help_text="Порожньо — ставка з довідника вантажів")
    packaging = models.CharField("пакування", max_length=100, default="Навалом")
    accompanying_docs = models.CharField("супровідні документи", max_length=300, blank=True)

    total_t = models.DecimalField(
        "обсяг, т", max_digits=9, decimal_places=2, validators=[MinValueValidator(Decimal("1"))]
    )
    trip_t = models.DecimalField(
        "обсяг рейсу, т", max_digits=5, decimal_places=2, default=Decimal("25"),
        validators=[MinValueValidator(Decimal("1"))],
    )
    body = models.CharField("тип кузова", max_length=10, choices=body_choices)
    temperature = models.CharField(
        "температурний режим", max_length=50, blank=True, help_text="Напр. +2…+6 °C"
    )
    date_from = models.DateField("завантаження з")
    date_to = models.DateField("завантаження по")
    # Години вікна завантаження (рішення 29.12.2026, хвиля 3): «з 08:00 до 14:00» у кожен день періоду.
    # Необов'язкові: порожньо — у години роботи точки. Змінює замовник окремою дією (services.change_window).
    loading_time_from = models.TimeField("завантаження з (година)", null=True, blank=True)
    loading_time_to = models.TimeField("завантаження до (година)", null=True, blank=True)

    rate_unit = models.CharField("ставка", max_length=8, choices=RateUnit.choices, default=RateUnit.PER_T)
    budget_rate = models.DecimalField(
        "бюджет (ставка), грн", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Порожньо — запит цін у перевізників",
    )
    distance_km = models.PositiveIntegerField("відстань, км", null=True, blank=True)
    notes = models.TextField("примітки", blank=True)
    # Примітки до точок саме в цьому замовленні (Д-1): «ворота 3», «контакт на це замовлення — Петро».
    # Загальні примітки точки — у самій точці (Point.entrance_note).
    loading_point_note = models.CharField("примітка до пункту навантаження", max_length=500, blank=True)
    unloading_point_note = models.CharField("примітка до пункту розвантаження", max_length=500, blank=True)

    # Простої (розділ 5 структури) — умова угоди: замовник задає в замовленні, перевізник погоджується
    # пропозицією, умова переходить у договір-заявку. Норма окрема для завантаження й вивантаження
    # (рішення 28.12.2026). Ставка 0 — простій фіксується в ТТН, але не оплачується.
    loading_free_hours = models.DecimalField(
        "безкоштовний час на завантаженні, год", max_digits=4, decimal_places=1, default=Decimal("3"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("72"))],
        help_text="Скільки годин машина стоїть на завантаженні без оплати",
    )
    loading_idle_rate = models.DecimalField(
        "ставка простою на завантаженні, грн/год", max_digits=8, decimal_places=2, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Оплата кожної години понад безкоштовний час; 0 — простій не оплачується",
    )
    unloading_free_hours = models.DecimalField(
        "безкоштовний час на вивантаженні, год", max_digits=4, decimal_places=1, default=Decimal("3"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("72"))],
        help_text="Скільки годин машина стоїть на вивантаженні (до приймання) без оплати",
    )
    unloading_idle_rate = models.DecimalField(
        "ставка простою на вивантаженні, грн/год", max_digits=8, decimal_places=2, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Оплата кожної години понад безкоштовний час; 0 — простій не оплачується",
    )

    # Компенсація холостої подачі (ПС-19): замовник скасовує рейс менш ніж за CANCEL_NOTICE_HOURS до початку
    # завантаження — перевізник отримує цей відсоток фрахту рейсу. Порожньо — компенсації немає.
    # Перевізник бачить умову до пропозиції; вона переходить у договір-заявку. Гроші поки лише показуються.
    CANCEL_NOTICE_HOURS = 12
    idle_run_percent = models.DecimalField(
        "компенсація холостої подачі, % фрахту", max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
        help_text="Якщо замовник скасує рейс менш ніж за 12 год до початку завантаження; порожньо — без компенсації",
    )

    # Компенсації недовозу (задача 2.7, docs/exception-processes.md 4.2): норма природного убутку й
    # похибка ваг (ПС-11) — допуск, понад який недостача компенсується за ціною вантажу; і за якою вагою
    # рахується фрахт при ставці за тонну (ПС-14, за замовчуванням — за меншою з двох ваг).
    class FreightWeight(models.TextChoices):
        MIN = "min", "за меншою з двох ваг (завантаження чи вивантаження)"
        UNLOADED = "unloaded", "за вагою на вивантаженні"
        LOADED = "loaded", "за вагою на завантаженні"

    natural_loss_percent = models.DecimalField(
        "норма природного убутку, %", max_digits=5, decimal_places=3, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("5"))],
        help_text="Порожньо — норма з довідника вантажів",
    )
    scale_tolerance_percent = models.DecimalField(
        "допустима похибка ваг, %", max_digits=5, decimal_places=3, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("2"))],
        help_text="Додається до норми убутку: недостача в межах суми не компенсується",
    )
    freight_weight = models.CharField(
        "фрахт за тонну — за вагою", max_length=8, choices=FreightWeight.choices, default=FreightWeight.MIN,
    )

    # Страхування вантажу (розділ 8). Поки заповнює замовник вручну; згодом — поліс через
    # integrations.insurance. Один поліс на весь обсяг замовлення діє для кожного його рейсу.
    insured = models.BooleanField("вантаж застраховано", default=False)
    insured_sum = models.DecimalField(
        "страхова сума, грн", max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("1"))],
    )
    insurer = models.CharField("страховик", max_length=200, blank=True)
    policy_number = models.CharField("№ поліса", max_length=50, blank=True)

    # Закриття замовлення (хвиля В): виконано (само або вручну замовником) чи скасовано.
    # closed_by порожнє при «виконано» — замовлення завершилося автоматично.
    closed_at = models.DateTimeField("закрито", null=True, blank=True, editable=False)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        editable=False, verbose_name="хто закрив",
    )
    close_reason = models.CharField("причина закриття", max_length=500, blank=True, editable=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        editable=False, verbose_name="створив",
    )
    created_at = models.DateTimeField("створено", auto_now_add=True)
    updated_at = models.DateTimeField("змінено", auto_now=True)

    class Meta:
        verbose_name = "замовлення"
        verbose_name_plural = "замовлення"
        ordering = ["-number"]
        # Вкладки списку замовлень і ринок (лише опубліковані) фільтрують за статусом.
        indexes = [models.Index(fields=["status"], name="order_status_idx")]

    def __str__(self):
        return f"№{self.number} {self.cargo_name}, {num(self.total_t)} т"

    def save(self, *args, **kwargs):
        if not self.vat_rate and self.cargo_type_id:
            self.vat_rate = self.cargo_type.vat_rate  # ставка ПДВ з довідника вантажів (хвиля 5)
        if self.number:
            super().save(*args, **kwargs)
            return
        # Номер — з лічильника під блокуванням (хвиля 5): два замовлення одночасно не отримають один номер,
        # а відкат збереження відкочує й лічильник (без пропусків). Не менше за наявний максимум — демо-замовлення
        # мають задані номери.
        with transaction.atomic():
            floor = (Order.objects.aggregate(m=Max("number"))["m"] or 1000) + 1
            self.number = Counter.next("order", floor)
            super().save(*args, **kwargs)

    @property
    def ttn_vat_rate(self) -> str:
        """Ставка ПДВ для ТТН: «none», якщо відправник — не платник ПДВ; інакше ставка замовлення
        (порожня — з довідника вантажів, а без нього 20 %)."""
        if self.shipper_id and not self.shipper.is_vat_payer:
            return VatRate.NONE
        if self.vat_rate:
            return self.vat_rate
        return self.cargo_type.vat_rate if self.cargo_type_id else VatRate.R20

    def clean(self):
        super().clean()
        errors = {}
        if self.date_from and self.date_to and self.date_to < self.date_from:
            errors["date_to"] = "Дата «по» не може бути раніше дати «з»."
        if self.loading_time_from and self.loading_time_to and self.loading_time_to <= self.loading_time_from:
            errors["loading_time_to"] = "Година «до» має бути пізніше години «з»."
        if self.total_t and self.trip_t and self.trip_t > self.total_t:
            errors["trip_t"] = "Обсяг рейсу більший за обсяг замовлення."
        if self.pk is None:
            try:
                require_active(BodyType, self.body, "body")  # довідник оператора (ОП-4)
            except ValidationError as e:
                errors.update(e.message_dict)
        if self.body == Trailer.Body.REEFER and not self.temperature:
            errors["temperature"] = "Для рефрижератора вкажіть температурний режим."
        # Точки — зі спільного довідника (Д-1): склад не обов'язково належить відправнику чи одержувачу
        # (зерно зберігається на чужому елеваторі). Перевіряємо призначення, а в новому замовленні —
        # що точка працює. Після збереження відправник і одержувач стають пов'язаними з точками.
        if self.loading_point_id:
            if not self.loading_point.for_loading:
                errors["loading_point"] = "У цій точці не завантажують."
            elif self.pk is None and not self.loading_point.is_active:
                errors["loading_point"] = "Ця точка не працює."
        if self.unloading_point_id:
            if not self.unloading_point.for_unloading:
                errors["unloading_point"] = "У цій точці не вивантажують."
            elif self.pk is None and not self.unloading_point.is_active:
                errors["unloading_point"] = "Ця точка не працює."
        if (self.loading_point_id and self.loading_point_id == self.unloading_point_id):
            errors["unloading_point"] = "Пункти навантаження й розвантаження збігаються."
        if errors:
            raise ValidationError(errors)

    # ── Обсяг і розподіл ──
    @property
    def planned_trips(self) -> int:
        return math.ceil(self.total_t / self.trip_t) if self.total_t and self.trip_t else 0

    @property
    def allocated_trips(self) -> int:
        return self.allocations.aggregate(s=Sum("trips"))["s"] or 0

    @property
    def free_trips(self) -> int:
        return max(self.planned_trips - self.allocated_trips, 0)

    # ── Вікно завантаження ──
    @property
    def loading_hours(self) -> str:
        """Години вікна: «з 08:00 до 14:00», «з 08:00», «до 14:00» або порожньо."""
        f, t = self.loading_time_from, self.loading_time_to
        parts = [f"з {f:%H:%M}" if f else "", f"до {t:%H:%M}" if t else ""]
        return " ".join(p for p in parts if p)

    @property
    def loading_window_display(self) -> str:
        """Вікно завантаження одним рядком: «12.01–15.01.2027, з 08:00 до 14:00»."""
        if not (self.date_from and self.date_to):
            return ""
        period = (f"{self.date_from:%d.%m.%Y}" if self.date_from == self.date_to
                  else f"{self.date_from:%d.%m}–{self.date_to:%d.%m.%Y}")
        return f"{period}, {self.loading_hours}" if self.loading_hours else period

    @property
    def rate_suffix(self) -> str:
        return "грн/т" if self.rate_unit == self.RateUnit.PER_T else "грн/рейс"

    @property
    def loss_norm_percent(self) -> Decimal:
        """Норма природного убутку цього замовлення, %: задана замовником або з довідника вантажів."""
        if self.natural_loss_percent is not None:
            return self.natural_loss_percent
        return self.cargo_type.natural_loss_percent if self.cargo_type_id else Decimal("0.5")


class Offer(models.Model):
    """Пропозиція перевізника на замовлення (Р-1)."""

    class Status(models.TextChoices):
        PENDING = "pending", "Нова"
        ACCEPTED = "accepted", "Прийнята"
        REJECTED = "rejected", "Відхилена"
        WITHDRAWN = "withdrawn", "Відкликана"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="offers", verbose_name="замовлення")
    carrier = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name="offers",
        limit_choices_to={"is_carrier": True}, verbose_name="перевізник",
    )
    rate = models.DecimalField(
        "ставка, грн", max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("1"))],
        help_text="У тих самих одиницях, що й замовлення: за тонну або за рейс",
    )
    trips = models.PositiveSmallIntegerField("рейсів", validators=[MinValueValidator(1)])
    comment = models.CharField("коментар", max_length=300, blank=True)
    status = models.CharField("статус", max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField("подано", auto_now_add=True)

    class Meta:
        verbose_name = "пропозиція перевізника"
        verbose_name_plural = "пропозиції перевізників"
        ordering = ["order", "rate"]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "carrier"], condition=Q(status="pending"),
                name="one_pending_offer_per_carrier",
                violation_error_message="Цей перевізник уже має нову пропозицію на це замовлення.",
            ),
        ]

    def __str__(self):
        return f"{self.carrier}: {self.trips} рейсів по {num(self.rate)} {self.order.rate_suffix}"

    def clean(self):
        super().clean()
        if not (self.order_id and self.carrier_id) or self.status != self.Status.PENDING:
            return
        if self.order.status != Order.Status.PUBLISHED:
            raise ValidationError("Пропозиції приймаються лише на опубліковане замовлення.")
        if self.trips and self.trips > self.order.free_trips:
            raise ValidationError(
                {"trips": f"Вільних рейсів у замовленні: {self.order.free_trips}."}
            )
        has_body = Trailer.objects.filter(
            carrier_id=self.carrier_id, body=self.order.body, is_active=True
        ).exists()
        if not has_body:
            raise ValidationError(
                f"У {self.carrier} немає власного причепа типу "
                f"«{self.order.get_body_display()}»: субпідрядники заборонені."
            )


class Allocation(models.Model):
    """Частина замовлення, закріплена за перевізником, і договір-заявка на неї (Р-2)."""

    class ContractStatus(models.TextChoices):
        DRAFT = "draft", "Сформовано"
        SIGNED_CUSTOMER = "signed_customer", "Підписав замовник"
        SIGNED = "signed", "Підписано обома"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="allocations", verbose_name="замовлення")
    carrier = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name="allocations",
        limit_choices_to={"is_carrier": True}, verbose_name="перевізник",
    )
    offer = models.OneToOneField(
        Offer, on_delete=models.SET_NULL, null=True, blank=True, related_name="allocation",
        verbose_name="пропозиція",
    )
    trips = models.PositiveSmallIntegerField("рейсів", validators=[MinValueValidator(1)])
    rate = models.DecimalField("ставка, грн", max_digits=10, decimal_places=2)
    contract_number = models.CharField("№ договору-заявки", max_length=30, blank=True)
    contract_status = models.CharField(
        "договір-заявка", max_length=16, choices=ContractStatus.choices, default=ContractStatus.DRAFT
    )
    signed_at = models.DateTimeField("підписано", null=True, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    # власний транспорт (рішення 30.12.2026): замовник везе частину рейсів своїм автопарком. Перевізник —
    # сам замовник; договору-заявки, рахунків, акта, резерву й плати платформи немає (orders.services.take_own_trips).
    own_fleet = models.BooleanField(
        "свій транспорт", default=False, editable=False,
        help_text="Рейси везе сам замовник власним автопарком: без договору-заявки, рахунків і плати платформи",
    )

    # --- Узгодження договору-заявки (хвиля 5, orders/contract_terms.py) ---
    # Умови з погодженої обома сторонами редакції договору. Порожньо — як у замовленні (спільна умова для
    # усіх перевізників); заповнено — сторони домовилися інакше саме в цьому договорі. Читати умови треба
    # через властивості нижче (loading_free_hours, loss_norm_percent…), а не з Order напряму.
    contract_date_from = models.DateField("завантаження з (за договором)", null=True, blank=True, editable=False)
    contract_date_to = models.DateField("завантаження по (за договором)", null=True, blank=True, editable=False)
    contract_loading_free_hours = models.DecimalField(
        "безкоштовний час на завантаженні, год (за договором)", max_digits=4, decimal_places=1,
        null=True, blank=True, editable=False,
    )
    contract_loading_idle_rate = models.DecimalField(
        "ставка простою на завантаженні, грн/год (за договором)", max_digits=8, decimal_places=2,
        null=True, blank=True, editable=False,
    )
    contract_unloading_free_hours = models.DecimalField(
        "безкоштовний час на вивантаженні, год (за договором)", max_digits=4, decimal_places=1,
        null=True, blank=True, editable=False,
    )
    contract_unloading_idle_rate = models.DecimalField(
        "ставка простою на вивантаженні, грн/год (за договором)", max_digits=8, decimal_places=2,
        null=True, blank=True, editable=False,
    )
    contract_loss_percent = models.DecimalField(
        "норма природного убутку, % (за договором)", max_digits=5, decimal_places=3,
        null=True, blank=True, editable=False,
    )
    contract_cargo_price_per_t = models.DecimalField(
        "ціна вантажу за т з ПДВ, грн (за договором)", max_digits=10, decimal_places=2,
        null=True, blank=True, editable=False,
    )
    payment_days = models.PositiveSmallIntegerField(
        "строк оплати, днів", null=True, blank=True, editable=False,
        help_text="Після підпису акта одержувачем; порожньо — за типовими умовами платформи",
    )
    special_terms = models.TextField("особливі умови", blank=True, editable=False)

    class Meta:
        verbose_name = "розподіл на перевізника"
        verbose_name_plural = "розподіл між перевізниками"
        ordering = ["order", "-trips"]
        constraints = [
            models.UniqueConstraint(fields=["order", "carrier"], name="one_allocation_per_carrier"),
            # власний транспорт: без пропозиції (і, отже, без договору з кимось іншим)
            models.CheckConstraint(
                condition=Q(own_fleet=False) | Q(offer__isnull=True), name="own_fleet_without_offer",
                violation_error_message="Свій транспорт не має пропозиції перевізника.",
            ),
        ]

    def __str__(self):
        if self.own_fleet:
            return f"№{self.order.number} → свій транспорт ({self.carrier}): {self.trips} рейсів"
        return f"№{self.order.number} → {self.carrier}: {self.trips} рейсів"

    def clean(self):
        super().clean()
        if self.own_fleet and self.order_id and self.carrier_id and self.carrier_id != self.order.customer_id:
            # субпідрядники заборонені: свій транспорт — лише автопарк самої компанії-замовника
            raise ValidationError({"carrier": "Свій транспорт — лише автопарк самого замовника."})
        if not self.order_id or not self.trips:
            return
        others = self.order.allocations.exclude(pk=self.pk).aggregate(s=Sum("trips"))["s"] or 0
        if others + self.trips > self.order.planned_trips:
            raise ValidationError(
                {"trips": f"Разом вийде {others + self.trips} рейсів, а в замовленні {self.order.planned_trips}."}
            )

    @property
    def volume_t(self) -> Decimal:
        return self.trips * self.order.trip_t

    @property
    def carrier_label(self) -> str:
        """Хто везе — для списків: перевізник або «свій транспорт» замовника."""
        return f"Свій транспорт ({self.carrier})" if self.own_fleet else str(self.carrier)

    @property
    def used_trips(self) -> int:
        """Скільки рейсів уже заплановано (крім скасованих)."""
        return self.trips_set.exclude(status="cancelled").count()

    @property
    def amount(self) -> Decimal:
        """Сума фрахту за договором (план). Свій транспорт — без фрахту."""
        if self.own_fleet:
            return Decimal("0")
        if self.order.rate_unit == Order.RateUnit.PER_T:
            return self.rate * self.volume_t
        return self.rate * self.trips

    # --- Узгодження договору-заявки: чинні умови цього договору (перевизначення або з замовлення) ---
    def _contract_term(self, own: str, order_value):
        value = getattr(self, own)
        return order_value if value is None else value

    @property
    def date_from(self):
        return self._contract_term("contract_date_from", self.order.date_from)

    @property
    def date_to(self):
        return self._contract_term("contract_date_to", self.order.date_to)

    @property
    def loading_free_hours(self) -> Decimal:
        return self._contract_term("contract_loading_free_hours", self.order.loading_free_hours)

    @property
    def loading_idle_rate(self) -> Decimal:
        return self._contract_term("contract_loading_idle_rate", self.order.loading_idle_rate)

    @property
    def unloading_free_hours(self) -> Decimal:
        return self._contract_term("contract_unloading_free_hours", self.order.unloading_free_hours)

    @property
    def unloading_idle_rate(self) -> Decimal:
        return self._contract_term("contract_unloading_idle_rate", self.order.unloading_idle_rate)

    @property
    def loss_norm_percent(self) -> Decimal:
        return self._contract_term("contract_loss_percent", self.order.loss_norm_percent)

    @property
    def cargo_price_per_t(self):
        return self._contract_term("contract_cargo_price_per_t", self.order.cargo_price_per_t)

    @property
    def period_display(self) -> str:
        """Період завантаження за договором з годинами вікна замовлення: «12.01–15.01.2027, з 08:00»."""
        f, t = self.date_from, self.date_to
        if not (f and t):
            return ""
        period = f"{f:%d.%m.%Y}" if f == t else f"{f:%d.%m}–{t:%d.%m.%Y}"
        hours = self.order.loading_hours
        return f"{period}, {hours}" if hours else period


# --- Узгодження договору-заявки (хвиля 5, рішення 30.12.2026) --------------------------------------------

class ContractRevision(models.Model):
    """Редакція договору-заявки: умови, що впливають на гроші, і хто їх запропонував.

    Редакція 1 — з даних угоди (погоджена одразу). Далі будь-яка сторона пропонує зміни; друга погоджує,
    відхиляє з коментарем або пропонує свою редакцію. Погоджена редакція стає чинними умовами розподілу
    (поля contract_* в Allocation). Підписується лише погоджена обома редакція. Логіка — orders/contract_terms.py.
    """

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Запропоновано"
        ACCEPTED = "accepted", "Погоджено"
        REJECTED = "rejected", "Відхилено"
        SUPERSEDED = "superseded", "Замінено новою редакцією"
        WITHDRAWN = "withdrawn", "Відкликано"

    allocation = models.ForeignKey(
        Allocation, on_delete=models.CASCADE, related_name="revisions", verbose_name="договір-заявка",
    )
    number = models.PositiveSmallIntegerField("№ редакції")
    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        verbose_name="хто запропонував (компанія)", help_text="Порожньо — редакція з даних угоди",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто запропонував",
    )
    created_at = models.DateTimeField("запропоновано", default=timezone.now)
    status = models.CharField("стан", max_length=12, choices=Status.choices, default=Status.PROPOSED)
    comment = models.CharField("коментар автора", max_length=1000, blank=True)
    terms = models.JSONField("умови", help_text="Значення змінюваних умов (рядки), див. contract_terms.TERMS")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто вирішив",
    )
    decided_at = models.DateTimeField("вирішено", null=True, blank=True)
    decision_comment = models.CharField("коментар до рішення", max_length=1000, blank=True)

    class Meta:
        verbose_name = "редакція договору-заявки"
        verbose_name_plural = "редакції договорів-заявок"
        ordering = ["allocation", "number"]
        constraints = [
            models.UniqueConstraint(fields=["allocation", "number"], name="contract_revision_number"),
            # непогоджена пропозиція одна: нова редакція замінює попередню
            models.UniqueConstraint(
                fields=["allocation"], condition=Q(status="proposed"), name="one_proposed_revision",
                violation_error_message="До цього договору вже є непогоджена пропозиція.",
            ),
        ]

    def __str__(self):
        return f"Договір-заявка {self.allocation.contract_number}, редакція {self.number} ({self.get_status_display()})"
