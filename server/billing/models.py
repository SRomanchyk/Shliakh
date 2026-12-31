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
