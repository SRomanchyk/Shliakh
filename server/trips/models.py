"""Рейси (= ТТН) і події рейсу (Р-3, розділ 5 структури).

Рейс — одна поїздка однієї зчіпки (тягач + причіп) з одним водієм у межах частини
замовлення, закріпленої за перевізником. Один рейс = одна ТТН.
Поля ТТН збираються із замовлення, профілів компаній і автопарку; при виїзді із
завантаження вони «заморожуються» в ttn_data, щоб документ більше не змінювався.
"""

import base64
import os
import secrets
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Sum
from django.utils import timezone

from fleet.models import Driver, Tractor, Trailer
from orders.models import Allocation, VatRate, num


def new_platform_code() -> str:
    """Код платформи для ТТН: «SHL-» + 8 знаків base32 (40 випадкових біт), напр. SHL-K7Q2-MX4D."""
    while True:
        raw = base64.b32encode(secrets.token_bytes(5)).decode()
        code = f"SHL-{raw[:4]}-{raw[4:]}"
        if not Trip.objects.filter(platform_code=code).exists():
            return code


class TtnCounter(models.Model):
    """Лічильник ТТН вантажовідправника на рік (хвиля 5). Рядок блокується до кінця транзакції створення
    рейсу: два рейси одночасно не отримають один номер, а відкат не лишає пропуску."""

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="ttn_counters",
                                verbose_name="вантажовідправник")
    year = models.PositiveSmallIntegerField("рік")
    last = models.PositiveIntegerField("останній виданий номер", default=0)

    class Meta:
        verbose_name = "лічильник ТТН"
        verbose_name_plural = "лічильники ТТН"
        constraints = [models.UniqueConstraint(fields=["company", "year"], name="ttn_counter_company_year")]

    def __str__(self):
        return f"{self.company}: {self.year} — {self.last}"


def next_ttn_number(shipper, year: int) -> str:
    """Наступний № ТТН у серії відправника: «<префікс>-<рік>-<6 цифр>». Викликати в транзакції, що зберігає рейс.
    Початковий номер (Company.ttn_start_number) діє, якщо більший за останній виданий цього року."""
    from companies.models import Company

    with transaction.atomic():
        TtnCounter.objects.get_or_create(company_id=shipper.pk, year=year)
        counter = TtnCounter.objects.select_for_update().get(company_id=shipper.pk, year=year)
        company = Company.objects.get(pk=shipper.pk)  # свіжі префікс і початковий номер
        prefix = company.ttn_series_prefix()
        counter.last = max(counter.last + 1, company.ttn_start_number)
        number = f"{prefix}-{year}-{counter.last:06d}"
        # префікс могла мати інша компанія раніше — номер не повторюємо
        while Trip.objects.filter(ttn_number=number).exists():
            counter.last += 1
            number = f"{prefix}-{year}-{counter.last:06d}"
        counter.save(update_fields=["last"])
        return number


class Trip(models.Model):
    class Status(models.TextChoices):
        PLANNED = "planned", "Заплановано"
        LOADING = "loading", "Завантаження"
        IN_TRANSIT = "in_transit", "В дорозі"
        UNLOADING = "unloading", "Розвантаження"
        DELIVERED = "delivered", "Доставлено"
        CANCELLED = "cancelled", "Скасовано"
        # Статусу «Спір» більше немає (рішення 29.12.2026): спір — позначка рейсу (open_disputes),
        # рейс іде далі своїми кроками. Старі рейси зі статусом «Спір» переведено міграцією 0008.

    ACTIVE = [Status.LOADING, Status.IN_TRANSIT, Status.UNLOADING]

    allocation = models.ForeignKey(
        Allocation, on_delete=models.PROTECT, related_name="trips_set", verbose_name="частина замовлення",
    )
    seq = models.PositiveSmallIntegerField("№ рейсу в замовленні", editable=False)
    # № ТТН у серії вантажовідправника на рік: «ПКХП-2027-000123» (хвиля 5, next_ttn_number). Рейси, створені
    # раніше, зберігають старий номер «1042/03» (№ замовлення / № рейсу в ньому).
    ttn_number = models.CharField("№ ТТН", max_length=30, unique=True, editable=False)
    # Внутрішній код платформи (хвиля 5): унікальний на всю платформу, для пошуку й майбутнього QR у ТТН.
    platform_code = models.CharField("код платформи", max_length=16, unique=True, editable=False)
    date = models.DateField("дата завантаження")
    status = models.CharField("статус", max_length=12, choices=Status.choices, default=Status.PLANNED)

    tractor = models.ForeignKey(Tractor, on_delete=models.PROTECT, related_name="trips", verbose_name="тягач")
    trailer = models.ForeignKey(
        Trailer, on_delete=models.PROTECT, related_name="trips", verbose_name="причіп", blank=True,
        help_text="Порожньо — візьметься причіп, зчеплений з тягачем на дату рейсу",
    )
    driver = models.ForeignKey(
        Driver, on_delete=models.PROTECT, related_name="trips", verbose_name="водій", blank=True,
        help_text="Порожньо — візьметься водій, прив'язаний до тягача на дату рейсу",
    )

    planned_t = models.DecimalField(
        "план, т", max_digits=6, decimal_places=2, blank=True,
        help_text="Порожньо — обсяг рейсу із замовлення",
    )
    loaded_t = models.DecimalField(
        "завантажено (нетто за талоном), т", max_digits=6, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.1")), MaxValueValidator(Decimal("60"))],
    )
    unloaded_t = models.DecimalField(
        "вивантажено (нетто за талоном), т", max_digits=6, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.1")), MaxValueValidator(Decimal("60"))],
    )
    loading_ticket = models.CharField("№ талону зважування (завантаження)", max_length=30, blank=True)
    unloading_ticket = models.CharField("№ талону зважування (вивантаження)", max_length=30, blank=True)

    arrived_loading_at = models.DateTimeField("прибув на завантаження", null=True, blank=True)
    departed_loading_at = models.DateTimeField("виїхав із завантаження", null=True, blank=True)
    eta_unloading_at = models.DateTimeField("очікуване прибуття (ETA)", null=True, blank=True)
    arrived_unloading_at = models.DateTimeField("прибув на вивантаження", null=True, blank=True)
    delivered_at = models.DateTimeField("вивантажено", null=True, blank=True)

    # Приймання (О-3) і підписи е-ТТН. Підпис — імітація; справжній — Вчасно ЕДО / Дія.Підпис.
    damage_note = models.TextField("акт: пошкодження, зауваження", blank=True)
    signed_shipper_at = models.DateTimeField("е-ТТН: підписав відправник", null=True, blank=True)
    signed_driver_at = models.DateTimeField("е-ТТН: підписав водій", null=True, blank=True)
    signed_consignee_at = models.DateTimeField("е-ТТН і акт: підписав одержувач", null=True, blank=True)

    ttn_data = models.JSONField("дані ТТН (зафіксовані)", null=True, blank=True, editable=False)
    created_at = models.DateTimeField("створено", auto_now_add=True)

    # Позначки рейсу, що не зупиняють його кроки (рішення 29.12.2026). Рахуються сервісами
    # (trips.services.refresh_dispute_flag, report_incident/clear_incident), а не вводяться руками.
    open_disputes = models.PositiveSmallIntegerField("відкритих спорів", default=0, editable=False)
    disputed_amount = models.DecimalField(
        "сума вимог у відкритих спорах, грн", max_digits=12, decimal_places=2, default=Decimal("0"),
        editable=False, help_text="Заморожується лише ця сума, а не весь резерв",
    )
    incident_since = models.DateTimeField(
        "інцидент з", null=True, blank=True, editable=False,
        help_text="ДТП чи поломка: час прибуття не рахується, доки диспетчер перевізника не зніме позначку",
    )
    incident_note = models.CharField("інцидент: що сталося", max_length=300, blank=True, editable=False)

    # --- переадресація й переїзд (хвиля 2, задача 2.6) ---
    # Власні точки й одержувач рейсу поверх замовлення: заповнюються лише погодженим запитом на зміну
    # (trips/change_services.py). Порожньо — як у замовленні. Беріть значення через cur_* нижче.
    loading_point_override = models.ForeignKey(
        "points.Point", on_delete=models.PROTECT, null=True, blank=True, related_name="+", editable=False,
        verbose_name="пункт навантаження (переїзд)",
    )
    unloading_point_override = models.ForeignKey(
        "points.Point", on_delete=models.PROTECT, null=True, blank=True, related_name="+", editable=False,
        verbose_name="пункт розвантаження (переадресація)",
    )
    consignee_override = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, null=True, blank=True, related_name="+", editable=False,
        verbose_name="вантажоодержувач (переадресація)",
    )
    loading_note_override = models.CharField("примітка до нового пункту навантаження", max_length=500,
                                             blank=True, editable=False)
    unloading_note_override = models.CharField("примітка до нового пункту розвантаження", max_length=500,
                                               blank=True, editable=False)

    class Meta:
        verbose_name = "рейс (ТТН)"
        verbose_name_plural = "рейси (ТТН)"
        ordering = ["-date", "ttn_number"]
        constraints = [
            models.UniqueConstraint(fields=["allocation", "seq"], name="unique_trip_seq"),
        ]
        # Списки рейсів у кабінетах фільтрують за статусом (вкладки) і за датою (від–до, сортування).
        indexes = [
            models.Index(fields=["status"], name="trip_status_idx"),
            models.Index(fields=["date"], name="trip_date_idx"),
            # фільтр «Зі спором» і лічильник вкладки: рейсів зі спором мало, індекс — лише на них
            models.Index(fields=["open_disputes"], name="trip_open_disputes_idx",
                         condition=models.Q(open_disputes__gt=0)),
        ]

    def __str__(self):
        return f"ТТН № {self.ttn_number}"

    @property
    def order(self):
        return self.allocation.order

    @property
    def carrier(self):
        return self.allocation.carrier

    @property
    def own_fleet(self) -> bool:
        """Свій транспорт замовника: без договору-заявки, рахунків, резерву й плати платформи."""
        return self.allocation.own_fleet

    # --- переадресація: поточні точки й одержувач рейсу (власні поля рейсу поверх замовлення) ---
    @property
    def cur_loading_point(self):
        return self.loading_point_override or self.order.loading_point

    @property
    def cur_unloading_point(self):
        return self.unloading_point_override or self.order.unloading_point

    @property
    def cur_consignee(self):
        return self.consignee_override or self.order.consignee

    @property
    def cur_consignee_id(self):
        return self.consignee_override_id or self.order.consignee_id

    @property
    def cur_loading_note(self) -> str:
        return self.loading_note_override if self.loading_point_override_id else self.order.loading_point_note

    @property
    def cur_unloading_note(self) -> str:
        return self.unloading_note_override if self.unloading_point_override_id else self.order.unloading_point_note

    @staticmethod
    def consignee_q(ids, prefix: str = "") -> models.Q:
        """Рейси, де одержувач (поточний, з урахуванням переадресації) — одна з компаній ids.
        prefix — шлях до рейсу з іншої моделі, напр. "trip__"."""
        return (models.Q(**{f"{prefix}consignee_override_id__in": ids})
                | models.Q(**{f"{prefix}consignee_override__isnull": True,
                              f"{prefix}allocation__order__consignee_id__in": ids}))

    @property
    def has_incident(self) -> bool:
        return self.incident_since is not None

    @property
    def shortage_t(self):
        if self.loaded_t is None or self.unloaded_t is None:
            return None
        return self.loaded_t - self.unloaded_t

    def save(self, *args, **kwargs):
        if self.seq and self.platform_code:
            super().save(*args, **kwargs)
            return
        # Новий рейс: № у замовленні, № ТТН у серії відправника й код платформи — в одній транзакції з
        # блокуванням замовлення й лічильника (хвиля 5): без однакових номерів і без пропусків при відкаті.
        with transaction.atomic():
            if not self.seq:
                from orders.models import Order

                order = Order.objects.select_for_update().select_related("shipper").get(pk=self.allocation.order_id)
                last = Trip.objects.filter(allocation__order=order).aggregate(m=models.Max("seq"))["m"] or 0
                self.seq = last + 1
                if not self.ttn_number:
                    self.ttn_number = next_ttn_number(order.shipper, self.date.year)
            if not self.platform_code:
                self.platform_code = new_platform_code()
            super().save(*args, **kwargs)

    @property
    def order_ref(self) -> str:
        """№ рейсу в замовленні, як було в старій нумерації ТТН: «1042/03»."""
        return f"{self.order.number}/{self.seq:02d}"

    def fill_from_fleet(self):
        """Причіп і водій беруться з прив'язок тягача на дату рейсу."""
        if self.tractor_id and self.date:
            if not self.trailer_id:
                trailer = self.tractor.trailer_on(self.date)
                if trailer:
                    self.trailer = trailer
            if not self.driver_id:
                driver = self.tractor.driver_on(self.date)
                if driver:
                    self.driver = driver
        if self.allocation_id and not self.planned_t:
            self.planned_t = self.allocation.order.trip_t

    def clean_fields(self, exclude=None):
        # Підставляємо причіп, водія й план до перевірки обов'язкових полів
        self.fill_from_fleet()
        super().clean_fields(exclude=exclude)

    def clean(self):
        self.fill_from_fleet()
        super().clean()
        if not (self.allocation_id and self.tractor_id and self.date):
            return
        a, order = self.allocation, self.allocation.order
        errors = []
        if self._state.adding:
            # Підписаний договір — достатня умова: чекати, доки розподілять увесь обсяг, не треба
            if order.status in (order.Status.COMPLETED, order.Status.CANCELLED):
                errors.append(f"Замовлення {order.get_status_display().lower()}: нові рейси не плануються.")
            if a.contract_status != Allocation.ContractStatus.SIGNED:
                errors.append("Рейси можна планувати лише після підписання договору-заявки обома сторонами.")
            used = a.trips_set.exclude(status=self.Status.CANCELLED).count()
            if used >= a.trips:
                errors.append(f"Своїм транспортом — {a.trips} рейсів, усі вже заплановано." if a.own_fleet
                              else f"За договором {a.trips} рейсів, усі вже заплановано.")
        if not (a.date_from <= self.date <= a.date_to):  # період — з договору-заявки (узгодження, хвиля 5)
            errors.append(f"Дата поза періодом завантаження ({a.date_from:%d.%m}–{a.date_to:%d.%m.%Y}).")
        if self.tractor.carrier_id != a.carrier_id:
            errors.append("Тягач не з автопарку цього перевізника: субпідрядники заборонені.")
        if not self.trailer_id:
            errors.append(f"На {self.date:%d.%m.%Y} до тягача {self.tractor.plate} не зчеплено причіп.")
        else:
            if self.trailer.carrier_id != a.carrier_id:
                errors.append("Причіп не з автопарку цього перевізника.")
            if self.trailer.body != order.body:
                errors.append(
                    f"Потрібен кузов «{order.get_body_display()}», а причіп — «{self.trailer.get_body_display()}»."
                )
            if self.planned_t and self.trailer.capacity_t < self.planned_t:
                errors.append(f"Вантажопідйомність причепа {num(self.trailer.capacity_t)} т менша за план.")
            if self.tractor.trailer_on(self.date) != self.trailer:
                errors.append(f"Причіп {self.trailer.plate} не зчеплений з тягачем на {self.date:%d.%m.%Y}.")
        if not self.driver_id:
            errors.append(f"На {self.date:%d.%m.%Y} до тягача {self.tractor.plate} не прив'язано водія.")
        else:
            if self.driver.carrier_id != a.carrier_id:
                errors.append("Водій не з цього перевізника.")
            if self.tractor.driver_on(self.date) != self.driver:
                errors.append(f"Водій {self.driver} не прив'язаний до тягача на {self.date:%d.%m.%Y}.")
            if self.driver.license_valid_to < self.date:
                errors.append(f"Посвідчення водія {self.driver} прострочене.")
        errors += self._blocked_fleet()
        if self.unloaded_t and not self.loaded_t:
            errors.append("Спершу внесіть вагу на завантаженні.")
        if errors:
            raise ValidationError(errors)

    def _blocked_fleet(self) -> list[str]:
        """Документи ТЗ: заблокованого оператором тягача, причіп чи водія не призначають на рейс. Рейс, на який
        його вже призначено до блокування, не зупиняється (довозить) — перевіряємо лише нове призначення."""
        from fleet.doc_checks import blocked_problem

        old = None if self._state.adding else \
            Trip.objects.filter(pk=self.pk).values("tractor_id", "trailer_id", "driver_id").first()
        errors = []
        for field in ("tractor", "trailer", "driver"):
            if old is not None and old[f"{field}_id"] == getattr(self, f"{field}_id"):
                continue
            problem = blocked_problem(getattr(self, field))
            if problem:
                errors.append(problem + ". Призначте інший.")
        return errors

    # ── ТТН ──
    def build_ttn(self) -> dict:
        """Усі поля ТТН з поточних даних (розділ 5 структури)."""
        o, c = self.order, self.carrier

        def company(x):
            return {"name": str(x), "code": x.code, "address": x.legal_address}

        vat_rate = o.ttn_vat_rate
        price = self.allocation.cargo_price_per_t if self.allocation_id else o.cargo_price_per_t

        return {
            "number": self.ttn_number,
            "date": self.date.isoformat(),
            "vehicle": {
                "tractor": f"{self.tractor.make_model}, {self.tractor.plate}",
                "trailer": f"{self.trailer.make_model}, {self.trailer.get_body_display().lower()}, {self.trailer.plate}",
                "transport_kind": "Вантажні перевезення автомобільним транспортом",
            },
            "carrier": company(c),
            "driver": {"name": self.driver.full_name, "license": self.driver.license_number},
            "customer": company(o.customer),
            "shipper": company(o.shipper),
            "consignee": company(self.cur_consignee),  # з урахуванням переадресації до завантаження
            # години вікна завантаження замовлення (хвиля 4); у зафіксованих раніше ТТН ключа немає
            "loading_hours": o.loading_hours,
            "loading_point": self.cur_loading_point.address,
            "unloading_point": self.cur_unloading_point.address,
            "cargo": {
                "name": o.cargo_name,
                "unit": "т",
                "quantity": num(self.loaded_t or self.planned_t),
                # ціна вантажу — з погодженої редакції договору-заявки (інакше з замовлення)
                "price_per_t": num(price) if price else "",
                "sum": num((self.loaded_t or self.planned_t) * price) if price else "",
                "packaging": o.packaging,
                "accompanying_docs": o.accompanying_docs,
                # форма № 1-ТН: ціна без ПДВ і сума ПДВ рахуються зі ставки замовлення (хвиля 5): з довідника
                # вантажів, змінює замовник; відправник — не платник ПДВ → «без ПДВ» (vat_rate="none",
                # vat_percent порожній). Температура — для вантажів із температурним режимом.
                # У зафіксованих раніше ТТН цих ключів немає (форма бере 20 %).
                "vat_rate": vat_rate,
                "vat_percent": "" if vat_rate == VatRate.NONE else vat_rate,
                "temperature": o.temperature,
            },
        }

    @property
    def ttn(self) -> dict:
        return self.ttn_data or self.build_ttn()


class TripEvent(models.Model):
    """Подія рейсу: зміна статусу, затримка, фото, інцидент. Основа журналу й трекінгу."""

    class Kind(models.TextChoices):
        STATUS = "status", "Статус"
        DELAY = "delay", "Затримка"
        PHOTO = "photo", "Фото"
        INCIDENT = "incident", "Інцидент"
        NOTE = "note", "Примітка"
        # Інциденти від водія (Д-4). ДТП і поломка — термінові: позначені «⚠» у журналі.
        ACCIDENT = "accident", "⚠ ДТП"
        BREAKDOWN = "breakdown", "⚠ Поломка"
        LOADING_ISSUE = "loading_issue", "Проблема на завантаженні"
        UNLOADING_ISSUE = "unloading_issue", "Проблема на вивантаженні"
        DISPUTE = "dispute", "Спір"

    # Що водій може повідомити кнопкою «Проблема»; «Інцидент» — це «Інше»
    INCIDENT_KINDS = [Kind.ACCIDENT, Kind.BREAKDOWN, Kind.LOADING_ISSUE, Kind.UNLOADING_ISSUE, Kind.INCIDENT]
    URGENT_KINDS = [Kind.ACCIDENT, Kind.BREAKDOWN]

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="events", verbose_name="рейс")
    kind = models.CharField("вид", max_length=16, choices=Kind.choices)
    status = models.CharField("новий статус", max_length=12, choices=Trip.Status.choices, blank=True)
    at = models.DateTimeField("час")
    note = models.CharField("опис", max_length=300, blank=True)
    delay_min = models.PositiveIntegerField("затримка, хв", null=True, blank=True)
    # ПС-17: простій під час повітряної тривоги рахується як звичайно, але подія позначена — сторони
    # бачать це в простої й можуть оскаржити через спір.
    air_alert = models.BooleanField("повітряна тривога", default=False)
    photo = models.FileField("фото", upload_to="trips/photos/%Y/%m/", blank=True)
    lat = models.DecimalField("широта", max_digits=9, decimal_places=6, null=True, blank=True)
    lng = models.DecimalField("довгота", max_digits=9, decimal_places=6, null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="хто"
    )
    # Дії з телефона водія можуть дійти із запізненням (немає зв'язку) і повторно. Телефон дає кожній дії
    # свій ідентифікатор: друга спроба з тим самим ідентифікатором не створює дубліката.
    # «at» — коли водій натиснув кнопку, «received_at» — коли подія дійшла на сервер.
    client_id = models.CharField("ідентифікатор дії з телефона", max_length=40, blank=True, default="",
                                 editable=False)
    received_at = models.DateTimeField("отримано сервером", null=True, blank=True, default=timezone.now,
                                       editable=False)

    class Meta:
        verbose_name = "подія рейсу"
        verbose_name_plural = "події рейсів"
        ordering = ["trip", "at"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "client_id"], condition=~models.Q(client_id=""), name="tripevent_client_id_once",
            ),
        ]

    def __str__(self):
        return f"{self.trip}: {self.get_kind_display()} {self.at:%d.%m %H:%M}"


def _days_setting(name: str, default: int) -> int:
    return int(getattr(settings, name, default))


def dispute_response_days() -> int:
    """Строк відповіді другої сторони на спір, днів (DISPUTE_RESPONSE_DAYS, за замовчуванням 3)."""
    return _days_setting("DISPUTE_RESPONSE_DAYS", 3)


def dispute_acceptance_days() -> int:
    """Скільки днів сторона може заперечити рішення оператора; мовчання — прийнято
    (DISPUTE_ACCEPTANCE_DAYS, за замовчуванням 5; ПС-9)."""
    return _days_setting("DISPUTE_ACCEPTANCE_DAYS", 5)


def shortage_dispute_hours() -> int:
    """Скільки годин після приймання вантажу можна відкрити спір про недостачу (SHORTAGE_DISPUTE_HOURS,
    за замовчуванням 24; рішення 29.12.2026, хвиля 2 — разом із правилами спорів)."""
    return _days_setting("SHORTAGE_DISPUTE_HOURS", 24)


def shortage_dispute_until(trip):
    """До коли можна відкрити спір про недостачу: SHORTAGE_DISPUTE_HOURS від приймання (delivered_at).
    До приймання строку ще немає — None. Інші види спорів цим строком не обмежені."""
    if trip.delivered_at is None:
        return None
    return trip.delivered_at + timedelta(hours=shortage_dispute_hours())


class Dispute(models.Model):
    """Спір за рейсом (ОП-3, docs/exception-processes.md розділ 3).

    Спір — позначка на рейсі, а не його статус: рейс іде далі своїми кроками (рішення 29.12.2026).
    Перебіг: відкрито (причина, сума вимоги, докази) → друга сторона договору відповідає у строк
    (згодна — врегульовано; не згодна чи мовчить — до оператора) → оператор ухвалює рекомендаційне
    рішення → сторони протягом DISPUTE_ACCEPTANCE_DAYS приймають або заперечують; мовчання = прийнято.
    Сума рахунку на фрахт не змінюється (рішення 28.12.2026); компенсації — окремими документами пізніше.
    """

    class Reason(models.TextChoices):
        SHORTAGE = "shortage", "Недостача"
        DAMAGE = "damage", "Пошкодження вантажу"
        IDLE = "idle", "Простій понад норму"
        LATE = "late", "Запізнення"
        MISMATCH = "mismatch", "Машина чи водій не відповідають ТТН"
        DOCUMENTS = "documents", "Документи"
        OTHER = "other", "Інше"

    class State(models.TextChoices):
        OPEN = "open", "Чекає відповіді другої сторони"
        ESCALATED = "escalated", "Передано оператору"
        REVIEW = "review", "Розглядає оператор"
        DECIDED = "decided", "Рішення оператора — чекає прийняття"
        SETTLED = "settled", "Врегульовано сторонами"
        RESOLVED = "resolved", "Вирішено"
        REJECTED = "rejected", "Вимогу відхилено"
        OBJECTED = "objected", "Рішення не прийнято стороною"

    class Role(models.TextChoices):
        CUSTOMER = "customer", "Замовник"
        CARRIER = "carrier", "Перевізник"
        SHIPPER = "shipper", "Вантажовідправник"
        CONSIGNEE = "consignee", "Вантажоодержувач"

    class Response(models.TextChoices):
        AGREE = "agree", "Згодна з вимогою"
        DISAGREE = "disagree", "Не згодна"

    class Escalation(models.TextChoices):
        NO_RESPONSE = "no_response", "Друга сторона не відповіла у строк"
        DISAGREE = "disagree", "Друга сторона не згодна"
        MANUAL = "manual", "Сторона передала оператору"

    ACTIVE = [State.OPEN, State.ESCALATED, State.REVIEW, State.DECIDED]
    WITH_OPERATOR = [State.ESCALATED, State.REVIEW]
    # Для простою й недостачі сума вимоги, якщо її не вказали, рахується з даних рейсу
    COMPUTED_REASONS = [Reason.IDLE, Reason.SHORTAGE]
    # Відкрити спір можна з початку завантаження (напр. простій на елеваторі) і до кінця рейсу
    ALLOWED_TRIP_STATUSES = [
        Trip.Status.LOADING, Trip.Status.IN_TRANSIT, Trip.Status.UNLOADING, Trip.Status.DELIVERED,
    ]

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="disputes", verbose_name="рейс")
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="хто відкрив",
    )
    opened_company = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="+", verbose_name="компанія, що відкрила",
    )
    opened_role = models.CharField("роль у рейсі", max_length=10, choices=Role.choices)
    reason = models.CharField("причина", max_length=10, choices=Reason.choices)
    description = models.TextField("опис")
    claim_amount = models.DecimalField(
        "сума вимоги, грн", max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="На час спору заморожується лише ця сума. Для простою й недостачі — рахується, якщо не вказано",
    )
    claim_computed = models.BooleanField("суму пораховано системою", default=False)
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.OPEN)
    response_due_at = models.DateTimeField("відповісти до", null=True, blank=True)

    # Відповідь другої сторони договору
    response = models.CharField("відповідь другої сторони", max_length=10, choices=Response.choices, blank=True)
    response_text = models.TextField("пояснення другої сторони", blank=True)
    responded_company = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        verbose_name="хто відповів (компанія)",
    )
    responded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="хто відповів",
    )
    responded_at = models.DateTimeField("коли відповіли", null=True, blank=True)

    escalated_at = models.DateTimeField("передано оператору", null=True, blank=True)
    escalation_reason = models.CharField("чому оператору", max_length=12, choices=Escalation.choices, blank=True)

    # Рішення оператора (рекомендаційне, ПС-9)
    resolution = models.TextField("рішення оператора", blank=True)
    decision_amount = models.DecimalField(
        "сума за рішенням, грн", max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    decision_rejects = models.BooleanField("рішення: вимогу відхилити", default=False)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="оператор, що ухвалив рішення",
    )
    decided_at = models.DateTimeField("коли ухвалено рішення", null=True, blank=True)
    acceptance_due_at = models.DateTimeField("заперечити до", null=True, blank=True)
    customer_accepted_at = models.DateTimeField("замовник прийняв рішення", null=True, blank=True)
    carrier_accepted_at = models.DateTimeField("перевізник прийняв рішення", null=True, blank=True)
    objection_text = models.TextField("заперечення", blank=True)
    objected_company = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        verbose_name="хто заперечив",
    )
    objected_at = models.DateTimeField("коли заперечено", null=True, blank=True)

    resolved_at = models.DateTimeField("коли закрито", null=True, blank=True)
    created_at = models.DateTimeField("відкрито", auto_now_add=True)

    class Meta:
        verbose_name = "спір"
        verbose_name_plural = "спори"
        ordering = ["-created_at"]
        constraints = [
            # Кілька спорів за рейсом можливі (простій на завантаженні, потім недостача), але не два
            # відкриті з тієї самої причини
            models.UniqueConstraint(
                fields=["trip", "reason"], condition=models.Q(state__in=["open", "escalated", "review", "decided"]),
                name="one_active_dispute_per_reason",
            ),
        ]

    def __str__(self):
        return f"Спір за {self.trip}: {self.get_reason_display().lower()}"

    @property
    def is_active(self) -> bool:
        return self.state in self.ACTIVE

    @property
    def respondent_role(self) -> str:
        """Друга сторона договору: на вимогу перевізника відповідає замовник, на решту — перевізник."""
        return self.Role.CUSTOMER if self.opened_role == self.Role.CARRIER else self.Role.CARRIER

    @property
    def respondent_company(self):
        return self.trip.order.customer if self.respondent_role == self.Role.CUSTOMER else self.trip.carrier

    @property
    def frozen_amount(self) -> Decimal:
        return (self.claim_amount or Decimal("0")) if self.is_active else Decimal("0")


class DisputeAttachment(models.Model):
    """Доказ у спорі: фото, скан акта, лабораторний аналіз. Додають ініціатор і друга сторона.
    Файл віддає лише захищений маршрут (api:dispute-file) учасникам рейсу."""

    MAX_MB = 10

    dispute = models.ForeignKey(Dispute, on_delete=models.CASCADE, related_name="attachments", verbose_name="спір")
    file = models.FileField("файл", upload_to="trips/disputes/%Y/%m/")
    company = models.ForeignKey("companies.Company", on_delete=models.PROTECT, related_name="+",
                                verbose_name="компанія")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто додав",
    )
    created_at = models.DateTimeField("додано", auto_now_add=True)

    class Meta:
        verbose_name = "доказ у спорі"
        verbose_name_plural = "докази у спорах"
        ordering = ["dispute", "created_at"]

    def __str__(self):
        return self.filename

    @property
    def filename(self) -> str:
        return os.path.basename(self.file.name or "")


class Review(models.Model):
    """Відгук замовника про перевізника після доставленого рейсу: оцінка 1–5 і короткий коментар.
    Один відгук на рейс; змінити можна протягом EDIT_DAYS днів після створення.
    Рейтинг перевізника — середня оцінка всіх його відгуків.
    Перевізник може один раз відповісти на відгук; відповідь показується під відгуком.
    Хвиля 4 (рішення 29.12.2026, хвиля 3): необов'язкові оцінки 1–5 за критеріями — вчасність, стан вантажу,
    документи — на додачу до загальної. Старі відгуки — без критеріїв (порожньо)."""

    EDIT_DAYS = 7
    REPLY_MAX = 1000
    # (поле, назва) — кабінет показує критерії в цьому порядку
    CRITERIA = [("punctuality", "Вчасність"), ("cargo_condition", "Стан вантажу"), ("documents", "Документи")]

    trip = models.OneToOneField(Trip, on_delete=models.CASCADE, related_name="review", verbose_name="рейс")
    carrier = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="reviews_received", verbose_name="перевізник",
    )
    customer = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="reviews_written", verbose_name="замовник",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="автор",
    )
    rating = models.PositiveSmallIntegerField(
        "оцінка", validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    punctuality = models.PositiveSmallIntegerField(
        "вчасність", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="Подача на завантаження й доставка вчасно",
    )
    cargo_condition = models.PositiveSmallIntegerField(
        "стан вантажу", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="Без недостачі, пошкоджень і змішування",
    )
    documents = models.PositiveSmallIntegerField(
        "документи", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="ТТН, талони, акти — вчасно й без помилок",
    )
    comment = models.CharField("коментар", max_length=500, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    updated_at = models.DateTimeField("змінено", auto_now=True)
    reply = models.TextField("відповідь перевізника", max_length=REPLY_MAX, blank=True)
    replied_at = models.DateTimeField("дата відповіді", null=True, blank=True)
    reply_author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="автор відповіді",
    )

    class Meta:
        verbose_name = "відгук про перевізника"
        verbose_name_plural = "відгуки про перевізників"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(rating__gte=1, rating__lte=5), name="review_rating_1_5"),
        ]

    def __str__(self):
        return f"{self.rating}★ {self.carrier} за {self.trip}"

    @property
    def editable_until(self):
        return self.created_at + timedelta(days=self.EDIT_DAYS)

    def can_edit(self, now=None) -> bool:
        return (now or timezone.now()) <= self.editable_until


def _avg(value):
    return round(float(value), 1) if value is not None else None


def carrier_ratings(carrier_ids) -> dict[int, dict]:
    """Рейтинги перевізників одним запитом: середня загальна оцінка (до десятих), кількість відгуків і середні
    за критеріями (хвиля 4; лише з відгуків, де критерій оцінено, — старі відгуки їх не тягнуть униз)."""
    ids = set(carrier_ids)
    out = {i: {"average": None, "count": 0, "criteria": {k: None for k, _ in Review.CRITERIA}} for i in ids}
    if not ids:
        return out
    aggs = {"avg": models.Avg("rating"), "n": models.Count("id")}
    aggs |= {f"c_{k}": models.Avg(k) for k, _ in Review.CRITERIA}
    for r in Review.objects.filter(carrier_id__in=ids).values("carrier_id").annotate(**aggs):
        out[r["carrier_id"]] = {"average": _avg(r["avg"]), "count": r["n"],
                                "criteria": {k: _avg(r[f"c_{k}"]) for k, _ in Review.CRITERIA}}
    return out


def carrier_rating(carrier_id) -> dict:
    """Рейтинг перевізника: середня оцінка (до десятих), кількість відгуків і середні за критеріями."""
    return carrier_ratings([carrier_id])[carrier_id]


# --- карта: координати й відгуки — відгук перевізника про замовника (рішення 29.12.2026, хвиля 2) -------

class CustomerReview(models.Model):
    """Відгук перевізника про замовника після доставленого рейсу — дзеркало `Review`.

    Загальна оцінка 1–5 і необов'язкові оцінки за критеріями: своєчасність оплати (резерв і розрахунок),
    простої на точках, чесність ваги; короткий коментар. Один відгук на рейс; змінити — EDIT_DAYS днів.
    Замовник може один раз відповісти. Рейтинг замовника — середня загальна оцінка."""

    EDIT_DAYS = 7
    REPLY_MAX = 1000
    # (поле, назва) — кабінет показує критерії в цьому порядку
    CRITERIA = [("payment", "Своєчасність оплати"), ("idle", "Простої на точках"), ("weight", "Чесність ваги")]

    trip = models.OneToOneField(Trip, on_delete=models.CASCADE, related_name="customer_review", verbose_name="рейс")
    customer = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="customer_reviews_received",
        verbose_name="замовник",
    )
    carrier = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="customer_reviews_written",
        verbose_name="перевізник",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="автор",
    )
    rating = models.PositiveSmallIntegerField("оцінка", validators=[MinValueValidator(1), MaxValueValidator(5)])
    payment = models.PositiveSmallIntegerField(
        "своєчасність оплати", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    idle = models.PositiveSmallIntegerField(
        "простої на точках", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="5 — без простоїв, 1 — довгі простої",
    )
    weight = models.PositiveSmallIntegerField(
        "чесність ваги", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    comment = models.CharField("коментар", max_length=500, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    updated_at = models.DateTimeField("змінено", auto_now=True)
    reply = models.TextField("відповідь замовника", max_length=REPLY_MAX, blank=True)
    replied_at = models.DateTimeField("дата відповіді", null=True, blank=True)
    reply_author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="автор відповіді",
    )

    class Meta:
        verbose_name = "відгук про замовника"
        verbose_name_plural = "відгуки про замовників"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(rating__gte=1, rating__lte=5),
                                   name="customer_review_rating_1_5"),
        ]

    def __str__(self):
        return f"{self.rating}★ {self.customer} за {self.trip}"

    @property
    def editable_until(self):
        return self.created_at + timedelta(days=self.EDIT_DAYS)

    def can_edit(self, now=None) -> bool:
        return (now or timezone.now()) <= self.editable_until


def customer_ratings(customer_ids) -> dict[int, dict]:
    """Рейтинги замовників одним запитом: середня оцінка, кількість і середні за критеріями."""
    ids = set(customer_ids)
    empty = {"average": None, "count": 0, "criteria": {k: None for k, _ in CustomerReview.CRITERIA}}
    out = {i: {**empty, "criteria": dict(empty["criteria"])} for i in ids}
    if not ids:
        return out
    aggs = {"avg": models.Avg("rating"), "n": models.Count("id")}
    aggs |= {f"c_{k}": models.Avg(k) for k, _ in CustomerReview.CRITERIA}
    for r in CustomerReview.objects.filter(customer_id__in=ids).values("customer_id").annotate(**aggs):
        out[r["customer_id"]] = {
            "average": round(float(r["avg"]), 1) if r["avg"] is not None else None,
            "count": r["n"],
            "criteria": {k: round(float(r[f"c_{k}"]), 1) if r[f"c_{k}"] is not None else None
                         for k, _ in CustomerReview.CRITERIA},
        }
    return out


def customer_rating(customer_id) -> dict:
    return customer_ratings([customer_id])[customer_id]


def order_progress(order) -> dict:
    """Прогрес замовлення за фактичною вагою на вивантаженні."""
    trips = Trip.objects.filter(allocation__order=order).exclude(status=Trip.Status.CANCELLED)
    delivered = trips.filter(status=Trip.Status.DELIVERED)
    delivered_t = delivered.aggregate(s=Sum("unloaded_t"))["s"] or Decimal(0)
    return {
        "delivered_t": delivered_t,
        "delivered_trips": delivered.count(),
        "active_trips": trips.filter(status__in=Trip.ACTIVE).count(),
        "planned_trips": trips.filter(status=Trip.Status.PLANNED).count(),
        "percent": int(delivered_t * 100 / order.total_t) if order.total_t else 0,
    }


class SiteReport(models.Model):
    """Повідомлення складу про машину на своїй точці (хвиля Д-1, docs/exception-processes.md розділ 6).

    - «Машина не відповідає ТТН» — відправник чи одержувач: інший номер, інший водій, не той кузов (з фото).
      Іде перевізнику, замовнику й оператору як скарга. Перевізник бачить суть, але не автора (рішення Сергія).
    - «Затримка відвантаження» — відправник: вантаж не готовий. Фіксує час і нову готовність; простій
      перевізника з цього моменту — з вини відправника.
    - «Відмова в прийманні» — одержувач, з причиною й фото. Рейс не скасовується: що далі (чекати,
      переадресувати, повернути), вирішують замовник і перевізник.
    Оператор бачить усі повідомлення в адмінці й позначає розглянуті.
    """

    class Kind(models.TextChoices):
        MISMATCH = "mismatch", "Машина не відповідає ТТН"
        LOADING_DELAY = "loading_delay", "Затримка відвантаження"
        REFUSAL = "refusal", "Відмова в прийманні"

    class Reason(models.TextChoices):
        # Машина не відповідає ТТН
        OTHER_PLATE = "other_plate", "Інший номер тягача чи причепа"
        OTHER_DRIVER = "other_driver", "Інший водій"
        WRONG_BODY = "wrong_body", "Не той кузов або стан кузова"
        # Затримка відвантаження
        NOT_READY = "not_ready", "Вантаж не готовий"
        # Відмова в прийманні
        QUALITY = "quality", "Якість вантажу"
        DOCUMENTS = "documents", "Документи"
        NO_SPACE = "no_space", "Немає місця"
        OTHER = "other", "Інше"

    REASONS = {
        Kind.MISMATCH: [Reason.OTHER_PLATE, Reason.OTHER_DRIVER, Reason.WRONG_BODY, Reason.OTHER],
        Kind.LOADING_DELAY: [Reason.NOT_READY, Reason.OTHER],
        Kind.REFUSAL: [Reason.QUALITY, Reason.DOCUMENTS, Reason.NO_SPACE, Reason.OTHER],
    }

    class Role(models.TextChoices):
        SHIPPER = "shipper", "Вантажовідправник"
        CONSIGNEE = "consignee", "Вантажоодержувач"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="site_reports", verbose_name="рейс")
    kind = models.CharField("вид", max_length=16, choices=Kind.choices)
    reason = models.CharField("причина", max_length=16, choices=Reason.choices)
    note = models.TextField("опис", blank=True)
    photo = models.FileField("фото", upload_to="trips/site_reports/%Y/%m/", blank=True)
    ready_at = models.DateTimeField("вантаж буде готовий", null=True, blank=True,
                                    help_text="Лише для затримки відвантаження")
    role = models.CharField("роль автора в рейсі", max_length=10, choices=Role.choices)
    company = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="+", verbose_name="компанія автора",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="хто повідомив",
    )
    created_at = models.DateTimeField("коли", default=timezone.now)
    reviewed_at = models.DateTimeField("розглянуто оператором", null=True, blank=True)
    operator_note = models.TextField("примітка оператора", blank=True)

    class Meta:
        verbose_name = "повідомлення складу"
        verbose_name_plural = "повідомлення складів"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.trip}: {self.get_kind_display().lower()}"


class TripChangeRequest(models.Model):
    """Запит на зміну рейсу (docs/exception-processes.md, правила 0.2.2–0.2.3; ПС-21, ПС-22).

    Один механізм для всіх змін умов рейсу: заміна машини чи водія, скасування замовником, а далі —
    переадресація (хвиля 2). Запит має вид, автора, що змінюється (було → стало), причину, хто має
    погодити, строк відповіді й стан. Коли погодження не потрібне (заміна машини того самого типу
    кузова), запит одразу «погоджено» й виконано — замовник лише дізнається.

    ТТН після завантаження не переписується: погоджена зміна в цей час — «відмітка до ТТН»
    (after_loading=True), її показують у картці рейсу й у ТТН для друку («Зміни після завантаження»).
    Історія екіпажів рейсу — це погоджені запити виду «заміна» (old_* → new_*).
    """

    class Kind(models.TextChoices):
        CREW = "crew", "Заміна машини чи водія"
        CANCEL = "cancel", "Скасування рейсу"
        # Хвиля 2 (задача 2.6): інший одержувач і його точка вивантаження; доплата — окремими полями.
        REDIRECT = "redirect", "Переадресація"
        # Переїзд: інша точка того самого відправника (до виїзду із завантаження) або того самого одержувача.
        RELOCATE = "relocate", "Переїзд"

    class State(models.TextChoices):
        PENDING = "pending", "Очікує відповіді"
        APPROVED = "approved", "Погоджено"
        REJECTED = "rejected", "Відхилено"
        WITHDRAWN = "withdrawn", "Скасовано"
        EXPIRED = "expired", "Протерміновано"

    class Side(models.TextChoices):
        NONE = "", "Не потрібно (лише сповіщення)"
        CUSTOMER = "customer", "Замовник"
        CARRIER = "carrier", "Перевізник"

    # Переадресація й переїзд (задача 2.6): що саме змінюється
    class Stage(models.TextChoices):
        LOADING = "loading", "Пункт навантаження"
        UNLOADING = "unloading", "Пункт розвантаження"

    class SurchargeUnit(models.TextChoices):
        PER_T = "per_t", "За тонну"
        PER_TRIP = "per_trip", "За рейс"

    # Види, які можна подати з кабінету
    ENABLED_KINDS = [Kind.CREW, Kind.CANCEL, Kind.REDIRECT, Kind.RELOCATE]
    ROUTE_KINDS = [Kind.REDIRECT, Kind.RELOCATE]

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="change_requests", verbose_name="рейс")
    kind = models.CharField("вид зміни", max_length=10, choices=Kind.choices)
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.PENDING)

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто запросив",
    )
    requested_company = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, related_name="+", verbose_name="компанія, що запросила",
    )
    requested_side = models.CharField("сторона, що запросила", max_length=10, choices=Side.choices[1:])
    approver_side = models.CharField("хто має погодити", max_length=10, choices=Side.choices, blank=True)
    reason = models.CharField("причина", max_length=500)

    # Що змінюється: [{"field": "tractor", "label": "Тягач", "old": "…", "new": "…"}, …] — для показу й ТТН
    changes = models.JSONField("що змінюється (було → стало)", default=list, blank=True)
    old_tractor = models.ForeignKey(Tractor, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
                                    verbose_name="тягач був")
    new_tractor = models.ForeignKey(Tractor, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
                                    verbose_name="тягач став")
    old_trailer = models.ForeignKey(Trailer, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
                                    verbose_name="причіп був")
    new_trailer = models.ForeignKey(Trailer, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
                                    verbose_name="причіп став")
    old_driver = models.ForeignKey(Driver, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
                                   verbose_name="водій був")
    new_driver = models.ForeignKey(Driver, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
                                   verbose_name="водій став")

    # Скасування замовником: компенсація холостої подачі (поки лише показується, резерв не рухається)
    compensation_percent = models.DecimalField(
        "компенсація холостої подачі, %", max_digits=5, decimal_places=2, null=True, blank=True,
    )
    compensation_amount = models.DecimalField(
        "компенсація холостої подачі, грн", max_digits=12, decimal_places=2, null=True, blank=True,
    )

    # --- переадресація й переїзд (задача 2.6) ---
    stage = models.CharField("що змінюється", max_length=10, choices=Stage.choices, blank=True)
    old_point = models.ForeignKey("points.Point", on_delete=models.PROTECT, null=True, blank=True,
                                  related_name="+", verbose_name="точка була")
    new_point = models.ForeignKey("points.Point", on_delete=models.PROTECT, null=True, blank=True,
                                  related_name="+", verbose_name="точка стала")
    old_consignee = models.ForeignKey("companies.Company", on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="+", verbose_name="одержувач був")
    new_consignee = models.ForeignKey("companies.Company", on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="+", verbose_name="одержувач став")
    point_note = models.CharField("примітка до нової точки (ворота, контакт)", max_length=500, blank=True)
    extra_km = models.PositiveIntegerField("додатковий пробіг, км", null=True, blank=True)
    # Доплата до фрахту — з ПДВ (рішення 28.12: ставка в договорі з ПДВ). Порожньо або 0 — без доплати.
    surcharge_unit = models.CharField("доплата", max_length=8, choices=SurchargeUnit.choices, blank=True)
    surcharge_rate = models.DecimalField("доплата, грн (з ПДВ) за одиницю", max_digits=10, decimal_places=2,
                                         null=True, blank=True)
    surcharge_amount = models.DecimalField("доплата за рейс, грн (з ПДВ, план)", max_digits=12, decimal_places=2,
                                           null=True, blank=True)
    proposed_rate = models.DecimalField("доплата, яку запропонував замовник", max_digits=10, decimal_places=2,
                                        null=True, blank=True)
    countered_at = models.DateTimeField("перевізник запропонував свою доплату", null=True, blank=True)
    countered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="+", verbose_name="хто запропонував свою доплату")
    idle_hours = models.DecimalField("простій на попередній точці понад норму, год", max_digits=6,
                                     decimal_places=2, null=True, blank=True)
    idle_amount = models.DecimalField("простій на попередній точці, грн", max_digits=12, decimal_places=2,
                                      null=True, blank=True)
    addendum_number = models.CharField("№ додаткової угоди", max_length=40, blank=True)
    addendum_customer_signed_at = models.DateTimeField("додаткову угоду підписав замовник", null=True, blank=True)
    addendum_carrier_signed_at = models.DateTimeField("додаткову угоду підписав перевізник", null=True, blank=True)
    driver_seen_at = models.DateTimeField("водій відкрив новий маршрут", null=True, blank=True)

    trip_status = models.CharField("статус рейсу на момент запиту", max_length=12, choices=Trip.Status.choices)
    after_loading = models.BooleanField(
        "після завантаження (відмітка до ТТН)", default=False,
        help_text="ТТН уже зафіксована: зміна показується окремою відміткою, ТТН не переписується",
    )
    lat = models.DecimalField("широта машини", max_digits=9, decimal_places=6, null=True, blank=True)
    lng = models.DecimalField("довгота машини", max_digits=9, decimal_places=6, null=True, blank=True)

    deadline = models.DateTimeField("відповісти до", null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто відповів",
    )
    decided_at = models.DateTimeField("коли відповіли", null=True, blank=True)
    decision_note = models.CharField("коментар до відповіді", max_length=500, blank=True)
    applied_at = models.DateTimeField("виконано в рейсі", null=True, blank=True)
    created_at = models.DateTimeField("подано", auto_now_add=True)

    class Meta:
        verbose_name = "запит на зміну рейсу"
        verbose_name_plural = "запити на зміну рейсу"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "kind"], condition=models.Q(state="pending"), name="one_pending_change_per_kind",
                violation_error_message="Такий запит за цим рейсом уже чекає відповіді.",
            ),
        ]
        indexes = [models.Index(fields=["state", "deadline"], name="tripchange_state_deadline")]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.trip} ({self.get_state_display().lower()})"

    @property
    def is_pending(self) -> bool:
        return self.state == self.State.PENDING

    def summary(self) -> str:
        """Одним рядком: «Тягач: АА1111 → ВВ2222; Водій: Іваненко → Петренко»."""
        return "; ".join(f"{c['label']}: {c['old'] or '—'} → {c['new'] or '—'}" for c in self.changes)

    # --- переадресація й переїзд (задача 2.6) ---
    @property
    def is_route_change(self) -> bool:
        return self.kind in self.ROUTE_KINDS

    @property
    def has_surcharge(self) -> bool:
        return bool(self.surcharge_rate) and self.surcharge_rate > 0

    @property
    def addendum_signed(self) -> bool:
        return self.addendum_customer_signed_at is not None and self.addendum_carrier_signed_at is not None

# Компенсації недовозів і пошкоджень (задача 2.7) — модель в окремому файлі
from .compensation_models import Compensation  # noqa: E402,F401
# переадресація: доплата — пропозиції складу змінити маршрут (кнопка «Запропонувати переадресацію»)
from .proposal_models import TripRouteProposal  # noqa: E402,F401
