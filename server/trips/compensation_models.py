"""Компенсація недовозу, пошкодження вантажу й коригування простою (задача 2.7,
docs/exception-processes.md розділ 4). Модель підключається з trips/models.py.

Одна компенсація — один спір. Документи будуються з даних рейсу й спору (trips/compensation.py):
- **претензія** перевізнику — замовник формує з відкритого спору про недостачу чи пошкодження
  (з розрахунком за формулою 4.2); відповідь перевізника — відповідь у спорі;
- **акт врегулювання** — формується, щойно спір закрито з сумою (сторони погодили або прийнято рішення
  оператора); підписують замовник і перевізник (підпис — заглушка integrations.signature, згодом Вчасно);
- **коригування простою до рахунку на фрахт** — для спору про простій (той самий акт, вид IDLE).

Рахунки на фрахт і на послуги платформи не змінюються (рішення 28.12.2026, розділ 4.5); плата платформи
при компенсації не повертається (ПС-15). Утримання з фрахту поки лише показується у «Фінансах»: реального
руху грошей немає, доки не підключено банк (хвиля 3).
"""

from decimal import Decimal

from django.conf import settings
from django.db import models


class Compensation(models.Model):
    class Kind(models.TextChoices):
        SHORTAGE = "shortage", "Недостача (недовіз)"
        DAMAGE = "damage", "Пошкодження вантажу"
        IDLE = "idle", "Коригування простою"

    class State(models.TextChoices):
        CLAIM = "claim", "Претензія — чекає рішення за спором"
        SETTLEMENT = "settlement", "Акт врегулювання — чекає підписів"
        SIGNED = "signed", "Акт врегулювання підписано"
        CANCELLED = "cancelled", "Вимогу не задоволено"

    class Method(models.TextChoices):
        WITHHOLD = "withhold", "Утримання з фрахту цього рейсу"
        INSURANCE = "insurance", "Страхове відшкодування"
        SEPARATE = "separate", "Окрема оплата перевізником"

    class Payer(models.TextChoices):
        CARRIER = "carrier", "Перевізник"
        CUSTOMER = "customer", "Замовник"

    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, related_name="compensations",
                             verbose_name="рейс")
    dispute = models.OneToOneField("trips.Dispute", on_delete=models.CASCADE, related_name="compensation",
                                   verbose_name="спір")
    number = models.CharField("№ документа", max_length=40, unique=True, editable=False)
    kind = models.CharField("вид", max_length=10, choices=Kind.choices)
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.CLAIM)
    payer = models.CharField(
        "хто платить", max_length=10, choices=Payer.choices, default=Payer.CARRIER,
        help_text="Недостача й пошкодження — перевізник; простій — та сторона, проти якої вирішено спір",
    )
    calc = models.JSONField("розрахунок (знімок даних рейсу)", default=dict, blank=True, editable=False)

    claimed_amount = models.DecimalField("сума претензії, грн", max_digits=12, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField("сума за актом врегулювання, грн", max_digits=12, decimal_places=2, null=True,
                                 blank=True)
    limit_amount = models.DecimalField(
        "межа: вартість втраченого чи ушкодженого вантажу, грн", max_digits=12, decimal_places=2, null=True,
        blank=True, help_text="Компенсація не більша за вартість вантажу (розділ 4.3)",
    )
    method = models.CharField("спосіб", max_length=10, choices=Method.choices, default=Method.WITHHOLD)
    freight_amount = models.DecimalField("фрахт рейсу на день акта, грн", max_digits=12, decimal_places=2,
                                         null=True, blank=True)
    withheld_amount = models.DecimalField(
        "утримується з фрахту, грн", max_digits=12, decimal_places=2, default=Decimal("0"),
        help_text="Не більше фрахту цього рейсу; решта — окремою вимогою (розділ 4.3)",
    )
    separate_amount = models.DecimalField("окремою вимогою, грн", max_digits=12, decimal_places=2,
                                          default=Decimal("0"))
    # Коригування простою: скільки простою в рахунку на фрахт і яким він має бути
    invoiced_idle = models.DecimalField("простій у рахунку, грн", max_digits=12, decimal_places=2, null=True,
                                        blank=True)

    claim_at = models.DateTimeField("претензію сформовано", null=True, blank=True)
    claim_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="+", verbose_name="хто сформував претензію")
    settlement_at = models.DateTimeField("акт сформовано", null=True, blank=True)
    settlement_due_at = models.DateTimeField("підписати акт до", null=True, blank=True)
    customer_signed_at = models.DateTimeField("акт підписав замовник", null=True, blank=True)
    carrier_signed_at = models.DateTimeField("акт підписав перевізник", null=True, blank=True)
    accepted_by_silence = models.BooleanField(
        "прийнято мовчанням", default=False,
        help_text="Рішення оператора: сторона не підписала й не заперечила у строк (розділ 4.6)",
    )
    created_at = models.DateTimeField("створено", auto_now_add=True)

    class Meta:
        verbose_name = "компенсація"
        verbose_name_plural = "компенсації"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["state"], name="compensation_state_idx")]

    def __str__(self):
        return f"{self.get_kind_display()} № {self.number}"

    @property
    def is_settled(self) -> bool:
        return self.state in (self.State.SETTLEMENT, self.State.SIGNED)
