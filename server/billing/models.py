"""Резерв оплати рейсу (ескроу; поки банку немає — кнопка-імітація) і рахунки за рейсом."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from trips.models import Trip


class TripPayment(models.Model):
    trip = models.OneToOneField(Trip, on_delete=models.CASCADE, related_name="payment", verbose_name="рейс")
    # Плата платформи на момент резерву: грн за тонну (з 29.12.2026). У резервах, зроблених раніше,
    # замість неї — відсоток від фрахту (commission_percent); такі рейси рахуються за відсотком.
    fee_per_t = models.DecimalField("плата платформи, грн/т", max_digits=8, decimal_places=2, null=True,
                                    blank=True)
    commission_percent = models.DecimalField("комісія платформи, % (старі резерви)", max_digits=5,
                                             decimal_places=2, null=True, blank=True)
    reserved_amount = models.DecimalField("зарезервовано, грн", max_digits=12, decimal_places=2)
    reserved_at = models.DateTimeField("зарезервовано", auto_now_add=True)
    reserved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто зарезервував",
    )
    # переадресація: доплата — погоджена доплата за зміну маршруту й простій на попередній точці
    # резервуються окремою сумою поверх резерву фрахту (billing.services.reserve_redirect)
    redirect_reserved = models.DecimalField("доплату за зміну маршруту зарезервовано, грн", max_digits=12,
                                            decimal_places=2, default=Decimal("0"))
    redirect_reserved_at = models.DateTimeField("доплату за зміну маршруту зарезервовано", null=True, blank=True)

    class Meta:
        verbose_name = "резерв оплати"
        verbose_name_plural = "резерви оплати"
        ordering = ["-reserved_at"]

    def __str__(self):
        return f"Резерв {self.trip.ttn_number}: {self.reserved_amount} грн"


class Invoice(models.Model):
    """Рахунок за рейсом. Два види: на фрахт (від перевізника замовнику) і на послуги платформи
    (від платформи замовнику; вид у коді — commission). Виставляється, коли рейс доставлено й відома фактична вага.

    Рахунок на фрахт має рядки простою понад норму, якщо він оплачується: на завантаженні (поля idle_*)
    і на вивантаженні (поля unloading_idle_*) — у кожної точки своя ставка. Плата платформи на простій
    не нараховується.

    Номер — послідовний у межах виставника й календарного року; разом із датою й сумами
    фіксується при створенні й більше не змінюється. Реквізити сторін (назва, ЄДРПОУ, ІПН, адреса,
    IBAN, банк) теж фіксуються знімком при створенні (рішення 28.12.2026): якщо компанія згодом
    змінить IBAN, виставлений рахунок лишається таким, яким був.
    """

    class Kind(models.TextChoices):
        FREIGHT = "freight", "Рахунок на фрахт"
        COMMISSION = "commission", "Рахунок на послуги платформи"

    kind = models.CharField("вид", max_length=10, choices=Kind.choices)
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="invoices", verbose_name="рейс")
    issuer = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT, null=True, blank=True, related_name="invoices_issued",
        verbose_name="виставник", help_text="Порожньо — платформа (рахунок на послуги платформи)",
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
    # Рядок рахунку на фрахт — оплата простою понад норму на завантаженні (години × ставка з замовлення).
    # 0 — простою немає або він не оплачується. У рахунках, виставлених до розділення норм, тут
    # простій обох точок одним рядком.
    idle_description = models.CharField("простій на завантаженні: найменування", max_length=300, blank=True,
                                        editable=False)
    idle_hours = models.DecimalField("простій на завантаженні, год", max_digits=7, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    idle_price = models.DecimalField("ставка простою на завантаженні, грн/год", max_digits=10, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    idle_total = models.DecimalField("сума простою на завантаженні, грн", max_digits=12, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    # Те саме для вивантаження (до моменту приймання) — своя норма й ставка.
    unloading_idle_description = models.CharField("простій на вивантаженні: найменування", max_length=300,
                                                  blank=True, editable=False)
    unloading_idle_hours = models.DecimalField("простій на вивантаженні, год", max_digits=7, decimal_places=2,
                                               default=Decimal("0"), editable=False)
    unloading_idle_price = models.DecimalField("ставка простою на вивантаженні, грн/год", max_digits=10,
                                               decimal_places=2, default=Decimal("0"), editable=False)
    unloading_idle_total = models.DecimalField("сума простою на вивантаженні, грн", max_digits=12,
                                               decimal_places=2, default=Decimal("0"), editable=False)
    # переадресація: доплата — рядки рахунку на фрахт за погодженими змінами маршруту: доплата перевізнику
    # й простій понад норму на попередній точці; [{description, quantity, unit, price, total}, …]
    redirect_lines = models.JSONField("доплата за зміну маршруту: рядки", default=list, blank=True, editable=False)
    redirect_total = models.DecimalField("доплата за зміну маршруту разом, грн", max_digits=12, decimal_places=2,
                                         default=Decimal("0"), editable=False)
    # Знімок реквізитів сторін на момент виставлення: name, code (ЄДРПОУ/РНОКПП), vat_number (ІПН),
    # address, iban, bank, vat_payer. Для рахунку на комісію виставник — платформа (з налаштувань).
    issuer_details = models.JSONField("реквізити виставника (знімок)", default=dict, blank=True, editable=False)
    payer_details = models.JSONField("реквізити платника (знімок)", default=dict, blank=True, editable=False)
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

    @property
    def idle_sum(self) -> Decimal:
        """Простій разом (завантаження й вивантаження)."""
        return (self.idle_total or Decimal(0)) + (self.unloading_idle_total or Decimal(0))


class CompanyTariff(models.Model):
    """Індивідуальна плата платформи для замовника на період «з … по …» (рішення 29.12.2026).

    Поза періодами діє загальна ставка PLATFORM_FEE_PER_T. Пільговий перший місяць (0 грн/т)
    створюється сам, коли нова компанія вперше публікує замовлення (welcome=True); інші тарифи —
    домовленості з клієнтами — вносить оператор в адмінці. Якщо періоди перетинаються, діє той,
    що почався пізніше. Ставка фіксується в резерві рейсу, тож зміна тарифу не чіпає зарезервовані рейси.
    """

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="tariffs",
                                verbose_name="компанія")
    fee_per_t = models.DecimalField("плата платформи, грн/т", max_digits=8, decimal_places=2,
                                    validators=[MinValueValidator(Decimal(0))])
    valid_from = models.DateField("діє з")
    valid_to = models.DateField("діє по (включно)", null=True, blank=True, help_text="Порожньо — без кінця")
    welcome = models.BooleanField("пільговий перший місяць", default=False, editable=False)
    note = models.CharField("примітка", max_length=200, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто вніс",
    )

    class Meta:
        verbose_name = "тариф компанії"
        verbose_name_plural = "тарифи компаній"
        ordering = ["company", "-valid_from", "-id"]

    def __str__(self):
        until = f" по {self.valid_to:%d.%m.%Y}" if self.valid_to else ""
        return f"{self.company}: {self.fee_per_t} грн/т з {self.valid_from:%d.%m.%Y}{until}"

    def clean(self):
        if self.valid_to and self.valid_from and self.valid_to < self.valid_from:
            raise ValidationError({"valid_to": "Кінець періоду не може бути раніше за початок."})


# --- Коригування рахунків (хвиля 6: гроші й документи) -----------------------------------------------
# Виставлений рахунок не переписується: якщо після виставлення змінюється сума (виправлення ваги за
# талоном, підписане коригування простою за спором, доплата за зміну маршруту після рахунку), формується
# коригувальний документ «Коригування до рахунку № … від …» — було / стало / різниця. Правила — billing/corrections.py,
# коротко — docs/invoice-corrections.md.

class CorrectionCounter(models.Model):
    """Лічильник коригувань виставника на рік. Рядок блокується до кінця транзакції (select_for_update),
    тож два коригування одночасно не отримають один номер (як trips.TtnCounter).
    series — «c<id компанії>» або «platform» (платформа не є компанією, а NULL в унікальному ключі не ловить дублів)."""

    series = models.CharField("серія", max_length=20)
    year = models.PositiveSmallIntegerField("рік")
    last = models.PositiveIntegerField("останній виданий номер", default=0)

    class Meta:
        verbose_name = "лічильник коригувань"
        verbose_name_plural = "лічильники коригувань"
        constraints = [models.UniqueConstraint(fields=["series", "year"], name="correction_counter_series_year")]

    def __str__(self):
        return f"{self.series}: {self.year} — {self.last}"


class TripWeightCorrection(models.Model):
    """Виправлення ваги доставленого рейсу за талоном зважування (вносить оператор в адмінці).

    Стара й нова вага лишаються в записі; рейс отримує нову вагу, а виставлені рахунки — коригування."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="weight_corrections", verbose_name="рейс")
    old_loaded_t = models.DecimalField("було: вага на завантаженні, т", max_digits=8, decimal_places=3, null=True,
                                       blank=True, editable=False)
    old_unloaded_t = models.DecimalField("було: вага на вивантаженні, т", max_digits=8, decimal_places=3, null=True,
                                         blank=True, editable=False)
    loaded_t = models.DecimalField("вага на завантаженні, т", max_digits=8, decimal_places=3, null=True, blank=True,
                                   validators=[MinValueValidator(Decimal("0.001"))],
                                   help_text="Порожньо — не змінюється")
    unloaded_t = models.DecimalField("вага на вивантаженні, т", max_digits=8, decimal_places=3, null=True,
                                     blank=True, validators=[MinValueValidator(Decimal("0.001"))],
                                     help_text="Порожньо — не змінюється")
    ticket = models.CharField("№ талона зважування", max_length=50)
    reason = models.CharField("підстава", max_length=300,
                              help_text="Напр.: помилка в талоні, повторне зважування, рішення за спором")
    dispute = models.ForeignKey("trips.Dispute", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                verbose_name="за спором")
    created_at = models.DateTimeField("внесено", auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто вніс")

    class Meta:
        verbose_name = "виправлення ваги рейсу"
        verbose_name_plural = "виправлення ваги рейсів"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Виправлення ваги {self.trip.ttn_number} від {self.created_at:%d.%m.%Y}" if self.created_at \
            else f"Виправлення ваги {self.trip_id}"


class InvoiceCorrection(models.Model):
    """Коригування до рахунку (на фрахт чи на послуги платформи): рядки «було» й «стало», різниця (плюс —
    до доплати, мінус — до повернення), ПДВ, виділений з різниці, причина й посилання на підставу.

    Номер — «К-<№>/<рік>» у власній серії виставника на рік (CorrectionCounter). Реквізити сторін —
    знімок на момент коригування. «Було» — сума рахунку з усіма попередніми коригуваннями."""

    class Reason(models.TextChoices):
        WEIGHT = "weight", "Виправлення ваги за талоном"
        IDLE = "idle", "Коригування простою за спором"
        REDIRECT = "redirect", "Доплата за зміну маршруту після рахунку"
        OTHER = "other", "Інше"

    # До чого коригування: старий рахунок за рейсом (на фрахт чи на послуги платформи) або рахунок і акт на фрахт
    # з вибраних ТТН (freight_bill; рядок — за ТТН із поля trip). Заповнене рівно одне з двох.
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, null=True, blank=True, related_name="corrections",
                                verbose_name="рахунок за рейсом")
    freight_bill = models.ForeignKey("FreightBill", on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="corrections", verbose_name="рахунок і акт на фрахт")
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="invoice_corrections", verbose_name="рейс")
    issuer = models.ForeignKey("companies.Company", on_delete=models.PROTECT, null=True, blank=True,
                               related_name="+", verbose_name="виставник", help_text="Порожньо — платформа")
    payer = models.ForeignKey("companies.Company", on_delete=models.PROTECT, related_name="+", verbose_name="платник")
    series = models.CharField("серія", max_length=20, editable=False)
    year = models.PositiveSmallIntegerField("рік", editable=False)
    seq = models.PositiveIntegerField("№ за рік", editable=False)
    number = models.CharField("№ коригування", max_length=20, editable=False)
    date = models.DateField("дата", editable=False)
    reason = models.CharField("причина", max_length=10, choices=Reason.choices, editable=False)
    basis = models.CharField("підстава", max_length=300, editable=False)
    dispute = models.ForeignKey("trips.Dispute", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                verbose_name="спір", editable=False)
    compensation = models.ForeignKey("trips.Compensation", on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="invoice_corrections", verbose_name="акт за спором", editable=False)
    weight_correction = models.ForeignKey(TripWeightCorrection, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name="invoice_corrections", verbose_name="виправлення ваги",
                                          editable=False)
    # [{key, description, quantity, unit, price, total}, …] — числа рядками
    before_lines = models.JSONField("було: рядки", default=list, editable=False)
    after_lines = models.JSONField("стало: рядки", default=list, editable=False)
    before_total = models.DecimalField("було, грн", max_digits=12, decimal_places=2, editable=False)
    after_total = models.DecimalField("стало, грн", max_digits=12, decimal_places=2, editable=False)
    difference = models.DecimalField("різниця, грн", max_digits=12, decimal_places=2, editable=False,
                                     help_text="Плюс — замовник доплачує, мінус — повертається замовнику")
    vat = models.DecimalField("у т. ч. ПДВ у різниці, грн", max_digits=12, decimal_places=2, editable=False)
    vat_payer = models.BooleanField("виставник — платник ПДВ", editable=False)
    issuer_details = models.JSONField("реквізити виставника (знімок)", default=dict, editable=False)
    payer_details = models.JSONField("реквізити платника (знімок)", default=dict, editable=False)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто ініціював", editable=False)

    class Meta:
        verbose_name = "коригування до рахунку"
        verbose_name_plural = "коригування до рахунків"
        ordering = ["-year", "-seq"]
        constraints = [
            models.UniqueConstraint(fields=["series", "year", "seq"], name="invoice_correction_seq"),
            models.CheckConstraint(
                condition=(models.Q(invoice__isnull=False, freight_bill__isnull=True)
                           | models.Q(invoice__isnull=True, freight_bill__isnull=False)),
                name="invoice_correction_one_document"),
        ]

    def __str__(self):
        return f"Коригування № {self.number} від {self.date:%d.%m.%Y} до рахунку № {self.doc_number}"

    # --- документ, до якого коригування: старий рахунок за рейсом чи рахунок і акт на фрахт ---
    @property
    def doc_kind(self) -> str:
        return Invoice.Kind.FREIGHT if self.freight_bill_id else self.invoice.kind

    @property
    def doc_kind_display(self) -> str:
        return "Рахунок на фрахт" if self.freight_bill_id else self.invoice.get_kind_display()

    @property
    def doc_number(self) -> str:
        return self.freight_bill.invoice_number if self.freight_bill_id else self.invoice.number

    @property
    def doc_date(self):
        return self.freight_bill.date if self.freight_bill_id else self.invoice.date

# --- місячний акт платформи (billing/statements.py) ---------------------------------------------------------
# Зведений акт наданих послуг платформи за календарний місяць і рахунок за місяць на суму, ще не сплачену
# через резерви. Рядки акта — це вже виставлені рахунки на послуги платформи за рейсами (Invoice kind=commission):
# акт нічого не нараховує вдруге, а лише зводить їх; кожен рахунок за рейс потрапляє рівно в один акт
# (PlatformActLine.invoice — OneToOne). Пояснення — у докстрінгу billing/statements.py.

class StatementCounter(models.Model):
    """Лічильник номерів документів платформи на рік: акти (act) і рахунки за місяць (month_invoice).
    Рядок блокується до кінця транзакції (select_for_update), тож два закриття місяця одночасно
    не отримають один номер — так само, як trips.TtnCounter."""

    class Kind(models.TextChoices):
        ACT = "act", "Акт наданих послуг платформи"
        MONTH_INVOICE = "month_invoice", "Рахунок платформи за місяць"

    kind = models.CharField("вид", max_length=20, choices=Kind.choices)
    year = models.PositiveSmallIntegerField("рік")
    last = models.PositiveIntegerField("останній виданий номер", default=0)

    class Meta:
        verbose_name = "лічильник документів платформи"
        verbose_name_plural = "лічильники документів платформи"
        constraints = [models.UniqueConstraint(fields=["kind", "year"], name="statement_counter_kind_year")]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.year} — {self.last}"


class PlatformAct(models.Model):
    """Акт наданих послуг платформи замовнику за календарний місяць (+ рахунок за місяць, якщо є що сплатити).

    Номер, дата, суми й знімок реквізитів сторін фіксуються при створенні й більше не змінюються.
    Замовник підписує акт (імітація КЕП) або акт вважається прийнятим, якщо за PLATFORM_ACT_ACCEPT_DAYS днів
    не підписано й не заявлено зауважень. Зауваження бачить оператор."""

    class State(models.TextChoices):
        ISSUED = "issued", "Очікує підпису замовника"
        SIGNED = "signed", "Підписано замовником"
        ACCEPTED = "accepted", "Прийнято без зауважень (мовчання)"
        OBJECTED = "objected", "Є зауваження замовника"

    customer = models.ForeignKey("companies.Company", on_delete=models.PROTECT, related_name="platform_acts",
                                 verbose_name="замовник")
    period = models.DateField("місяць (перше число)")
    year = models.PositiveSmallIntegerField("рік", editable=False)
    seq = models.PositiveIntegerField("№ за рік", editable=False)
    number = models.CharField("№ акта", max_length=20, editable=False)
    date = models.DateField("дата акта", editable=False, help_text="Останній день місяця")
    total = models.DecimalField("разом, грн", max_digits=12, decimal_places=2, editable=False)
    vat = models.DecimalField("у т. ч. ПДВ, грн", max_digits=12, decimal_places=2, editable=False)
    vat_payer = models.BooleanField("платформа — платник ПДВ", editable=False)
    tonnes = models.DecimalField("тонн разом", max_digits=12, decimal_places=3, editable=False)
    reserved_total = models.DecimalField("сплачено через резерви, грн", max_digits=12, decimal_places=2,
                                         editable=False)
    due_total = models.DecimalField("до сплати за рахунком за місяць, грн", max_digits=12, decimal_places=2,
                                    editable=False)
    # Рахунок за місяць — лише якщо due_total > 0; свій ряд номерів (StatementCounter.MONTH_INVOICE)
    invoice_seq = models.PositiveIntegerField("№ рахунку за рік", null=True, blank=True, editable=False)
    invoice_number = models.CharField("№ рахунку за місяць", max_length=20, blank=True, editable=False)
    invoice_paid_at = models.DateTimeField("рахунок за місяць оплачено", null=True, blank=True,
                                           help_text="Позначає оператор (до підключення банку)")
    issuer_details = models.JSONField("реквізити платформи (знімок)", default=dict, blank=True, editable=False)
    payer_details = models.JSONField("реквізити замовника (знімок)", default=dict, blank=True, editable=False)
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.ISSUED)
    signed_at = models.DateTimeField("підписано", null=True, blank=True)
    signed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name="+", verbose_name="хто підписав")
    accepted_at = models.DateTimeField("прийнято мовчанням", null=True, blank=True)
    objection = models.TextField("зауваження замовника", blank=True)
    objected_at = models.DateTimeField("зауваження заявлено", null=True, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто закрив місяць",
                                   help_text="Порожньо — команда close_platform_month")

    class Meta:
        verbose_name = "акт послуг платформи"
        verbose_name_plural = "акти послуг платформи"
        ordering = ["-period", "-seq"]
        constraints = [
            models.UniqueConstraint(fields=["customer", "period"], name="platform_act_customer_period"),
            models.UniqueConstraint(fields=["year", "seq"], name="platform_act_seq_year"),
        ]

    def __str__(self):
        return f"Акт № {self.number} за {self.period:%m.%Y} — {self.customer}"


class PlatformActLine(models.Model):
    """Рядок акта — один рахунок на послуги платформи за рейсом (знімок даних на момент закриття місяця)."""

    act = models.ForeignKey(PlatformAct, on_delete=models.CASCADE, related_name="lines", verbose_name="акт")
    invoice = models.OneToOneField(Invoice, on_delete=models.PROTECT, related_name="platform_act_line",
                                   verbose_name="рахунок за рейсом")
    trip = models.ForeignKey(Trip, on_delete=models.PROTECT, related_name="+", verbose_name="рейс")
    ttn_number = models.CharField("ТТН", max_length=40)
    trip_date = models.DateField("дата рейсу")
    delivered_on = models.DateField("доставлено")
    route = models.CharField("маршрут", max_length=300)
    tonnes = models.DecimalField("тонн", max_digits=10, decimal_places=3)
    fee_per_t = models.DecimalField("ставка, грн/т", max_digits=8, decimal_places=2, null=True, blank=True,
                                    help_text="Порожньо — старий резерв із відсотком від фрахту")
    tariff = models.CharField("тариф", max_length=200, blank=True)
    total = models.DecimalField("сума, грн", max_digits=12, decimal_places=2)
    paid_by_reserve = models.BooleanField("сплачено через резерв рейсу", default=False)

    class Meta:
        verbose_name = "рядок акта платформи"
        verbose_name_plural = "рядки акта платформи"
        ordering = ["delivered_on", "id"]

    def __str__(self):
        return f"{self.ttn_number}: {self.total} грн"


# --- Рахунок і акт на фрахт з вибраних ТТН (billing/freight_bills.py) ---------------------------------------
# Рішення 31.12.2026: перевізник сам вибирає доставлені ТТН одного замовника й одним натисканням формує рахунок
# і акт виконаних робіт. Одна ТТН = один рядок; кожна ТТН — лише в одному чинному документі (анульований документ
# лишається в історії, а його ТТН знову можна вибрати). Окремі рахунки на фрахт за кожен рейс більше не формуються
# (старі Invoice kind=freight лишаються історичними документами).

class FreightBillCounter(models.Model):
    """Лічильник номерів рахунків і актів на фрахт перевізника на рік. Рядок блокується до кінця транзакції
    (select_for_update), тож два документи одночасно не отримають один номер (як trips.TtnCounter)."""

    class Kind(models.TextChoices):
        INVOICE = "invoice", "Рахунок на фрахт"
        ACT = "act", "Акт виконаних робіт"

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="+",
                                verbose_name="перевізник")
    kind = models.CharField("вид", max_length=10, choices=Kind.choices)
    year = models.PositiveSmallIntegerField("рік")
    last = models.PositiveIntegerField("останній виданий номер", default=0)

    class Meta:
        verbose_name = "лічильник рахунків і актів на фрахт"
        verbose_name_plural = "лічильники рахунків і актів на фрахт"
        constraints = [models.UniqueConstraint(fields=["company", "kind", "year"],
                                               name="freight_bill_counter_company_kind_year")]

    def __str__(self):
        return f"{self.company}: {self.get_kind_display()} {self.year} — {self.last}"


class FreightBill(models.Model):
    """Рахунок на фрахт і акт виконаних робіт (перевізник → замовник) за вибраними ТТН.

    Номери рахунку й акта — у серії перевізника на рік; номер, дата, суми й знімок реквізитів сторін
    фіксуються при формуванні й більше не змінюються (зміни після формування — коригування,
    billing/corrections.py). Замовник підписує акт (імітація КЕП) або пише зауваження; перевізник може
    анулювати документ до підпису — його ТТН повертаються до вибору."""

    class State(models.TextChoices):
        ISSUED = "issued", "Очікує підпису замовника"
        SIGNED = "signed", "Акт підписано замовником"
        OBJECTED = "objected", "Є зауваження замовника"
        CANCELLED = "cancelled", "Анульовано перевізником"

    carrier = models.ForeignKey("companies.Company", on_delete=models.PROTECT, related_name="freight_bills_issued",
                                verbose_name="перевізник (виставник)")
    customer = models.ForeignKey("companies.Company", on_delete=models.PROTECT, related_name="freight_bills_to_pay",
                                 verbose_name="замовник (платник)")
    year = models.PositiveSmallIntegerField("рік", editable=False)
    invoice_seq = models.PositiveIntegerField("№ рахунку за рік", editable=False)
    invoice_number = models.CharField("№ рахунку", max_length=20, editable=False)
    act_seq = models.PositiveIntegerField("№ акта за рік", editable=False)
    act_number = models.CharField("№ акта", max_length=20, editable=False)
    date = models.DateField("дата", editable=False)
    period_from = models.DateField("перший рейс", editable=False)
    period_to = models.DateField("останній рейс", editable=False)
    tonnes = models.DecimalField("тонн разом (за якими рахується фрахт)", max_digits=12, decimal_places=3,
                                 editable=False)
    freight_total = models.DecimalField("фрахт разом, грн", max_digits=12, decimal_places=2, editable=False)
    idle_total = models.DecimalField("простій разом, грн", max_digits=12, decimal_places=2, editable=False)
    redirect_total = models.DecimalField("доплати за зміну маршруту разом, грн", max_digits=12, decimal_places=2,
                                         editable=False)
    adjust_total = models.DecimalField("коригування простою за актами разом, грн", max_digits=12, decimal_places=2,
                                       editable=False, default=Decimal("0"))
    total = models.DecimalField("разом до сплати, грн", max_digits=12, decimal_places=2, editable=False)
    vat = models.DecimalField("у т. ч. ПДВ, грн", max_digits=12, decimal_places=2, editable=False,
                              help_text="0 — перевізник не платник ПДВ")
    vat_payer = models.BooleanField("перевізник — платник ПДВ", editable=False)
    issuer_details = models.JSONField("реквізити перевізника (знімок)", default=dict, blank=True, editable=False)
    payer_details = models.JSONField("реквізити замовника (знімок)", default=dict, blank=True, editable=False)
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.ISSUED)
    signed_at = models.DateTimeField("акт підписано", null=True, blank=True)
    signed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name="+", verbose_name="хто підписав")
    objection = models.TextField("зауваження замовника", blank=True)
    objected_at = models.DateTimeField("зауваження заявлено", null=True, blank=True)
    cancelled_at = models.DateTimeField("анульовано", null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="+", verbose_name="хто анулював")
    cancel_reason = models.CharField("причина анулювання", max_length=300, blank=True)
    created_at = models.DateTimeField("сформовано", auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто сформував")

    class Meta:
        verbose_name = "рахунок і акт на фрахт"
        verbose_name_plural = "рахунки й акти на фрахт"
        ordering = ["-date", "-invoice_seq"]
        constraints = [
            models.UniqueConstraint(fields=["carrier", "year", "invoice_seq"], name="freight_bill_invoice_seq"),
            models.UniqueConstraint(fields=["carrier", "year", "act_seq"], name="freight_bill_act_seq"),
        ]

    def __str__(self):
        return f"Рахунок № {self.invoice_number} і акт № {self.act_number} від {self.date:%d.%m.%Y}"

    @property
    def is_active(self) -> bool:
        return self.state != self.State.CANCELLED


class FreightBillLine(models.Model):
    """Рядок рахунку й акта — одна ТТН (знімок сум на момент формування).

    Поля описів простою й доплат — ті самі, що в старому рахунку за рейсом (Invoice), тож коригування
    (billing/corrections.py) рахує «було / стало» за тими самими правилами. active=False — документ анульовано;
    чинний рядок на ТТН може бути лише один (умовний унікальний ключ)."""

    bill = models.ForeignKey(FreightBill, on_delete=models.CASCADE, related_name="lines", verbose_name="документ")
    trip = models.ForeignKey(Trip, on_delete=models.PROTECT, related_name="freight_bill_lines", verbose_name="ТТН")
    active = models.BooleanField("чинний", default=True, editable=False)
    position = models.PositiveSmallIntegerField("№ рядка", editable=False)
    ttn_number = models.CharField("№ ТТН", max_length=40, editable=False)
    trip_date = models.DateField("дата ТТН", editable=False)
    delivered_on = models.DateField("доставлено", editable=False)
    order_number = models.PositiveIntegerField("№ замовлення", editable=False)
    contract_number = models.CharField("№ договору-заявки", max_length=40, blank=True, editable=False)
    route = models.CharField("маршрут", max_length=300, editable=False)
    cargo = models.CharField("вантаж", max_length=200, editable=False)
    description = models.CharField("найменування послуги", max_length=500, editable=False)
    quantity = models.DecimalField("кількість (вага для фрахту або 1 рейс)", max_digits=10, decimal_places=3,
                                   editable=False)
    unit = models.CharField("од.", max_length=10, editable=False)
    price = models.DecimalField("ставка, грн", max_digits=12, decimal_places=2, editable=False)
    weight_t = models.DecimalField("вага, т (за якою рахується фрахт)", max_digits=10, decimal_places=3, null=True,
                                   blank=True, editable=False)
    freight = models.DecimalField("фрахт, грн", max_digits=12, decimal_places=2, editable=False)
    idle_description = models.CharField("простій на завантаженні: найменування", max_length=300, blank=True,
                                        editable=False)
    idle_hours = models.DecimalField("простій на завантаженні, год", max_digits=7, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    idle_price = models.DecimalField("ставка простою на завантаженні, грн/год", max_digits=10, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    idle_total = models.DecimalField("сума простою на завантаженні, грн", max_digits=12, decimal_places=2,
                                     default=Decimal("0"), editable=False)
    unloading_idle_description = models.CharField("простій на вивантаженні: найменування", max_length=300,
                                                  blank=True, editable=False)
    unloading_idle_hours = models.DecimalField("простій на вивантаженні, год", max_digits=7, decimal_places=2,
                                               default=Decimal("0"), editable=False)
    unloading_idle_price = models.DecimalField("ставка простою на вивантаженні, грн/год", max_digits=10,
                                               decimal_places=2, default=Decimal("0"), editable=False)
    unloading_idle_total = models.DecimalField("сума простою на вивантаженні, грн", max_digits=12,
                                               decimal_places=2, default=Decimal("0"), editable=False)
    redirect_lines = models.JSONField("доплата за зміну маршруту: рядки", default=list, blank=True, editable=False)
    redirect_total = models.DecimalField("доплата за зміну маршруту разом, грн", max_digits=12, decimal_places=2,
                                         default=Decimal("0"), editable=False)
    # підписані до формування акти коригування простою за спорами: [{key, description, quantity, unit, price, total}]
    adjust_lines = models.JSONField("коригування простою за актами: рядки", default=list, blank=True, editable=False)
    adjust_total = models.DecimalField("коригування простою разом, грн", max_digits=12, decimal_places=2,
                                       default=Decimal("0"), editable=False)
    total = models.DecimalField("сума за ТТН, грн", max_digits=12, decimal_places=2, editable=False)

    kind = "freight"  # для billing/corrections.py: рядок поводиться як рахунок на фрахт

    class Meta:
        verbose_name = "ТТН у рахунку й акті на фрахт"
        verbose_name_plural = "ТТН у рахунках і актах на фрахт"
        ordering = ["bill", "position"]
        constraints = [models.UniqueConstraint(fields=["trip"], condition=models.Q(active=True),
                                               name="freight_bill_line_one_active_per_trip")]

    def __str__(self):
        return f"{self.ttn_number}: {self.total} грн"

    @property
    def idle_sum(self) -> Decimal:
        return (self.idle_total or Decimal(0)) + (self.unloading_idle_total or Decimal(0))
