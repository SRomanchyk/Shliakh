import hashlib
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.db.models import Q

from .validators import validate_company_code, validate_scan, validate_ttn_prefix, validate_ua_iban, validate_vat_number


class Company(models.Model):
    """Учасник платформи (С-1). Одна компанія може мати кілька ролей."""

    class LegalForm(models.TextChoices):
        TOV = "ТОВ", "ТОВ"
        FOP = "ФОП", "ФОП"
        PP = "ПП", "ПП"
        PSP = "ПСП", "ПСП"
        FG = "ФГ", "ФГ"
        SG = "СТОВ", "СТОВ"
        AT = "АТ", "АТ"
        PRAT = "ПрАТ", "ПрАТ"
        OTHER = "Інше", "Інше"

    class Accreditation(models.IntegerChoices):
        NONE = 0, "Не акредитовано"
        BASIC = 1, "Рівень 1: реквізити перевірено"
        DOCS = 2, "Рівень 2: документи перевірено"
        FULL = 3, "Рівень 3: повна перевірка"

    legal_form = models.CharField("форма", max_length=10, choices=LegalForm.choices)
    name = models.CharField("назва", max_length=200, help_text="Без форми власності, напр. «Агро-Схід»")
    code = models.CharField(
        "ЄДРПОУ / РНОКПП", max_length=10, unique=True, validators=[validate_company_code],
        help_text="8 цифр для юрособи, 10 цифр для ФОП",
    )
    is_vat_payer = models.BooleanField("платник ПДВ", default=False)
    vat_number = models.CharField(
        "ІПН платника ПДВ", max_length=12, blank=True, validators=[validate_vat_number]
    )
    legal_address = models.CharField("юридична адреса", max_length=300)
    phone = models.CharField("телефон", max_length=20, blank=True)
    email = models.EmailField("e-mail", blank=True)
    iban = models.CharField("рахунок IBAN", max_length=29, blank=True, validators=[validate_ua_iban])
    bank_name = models.CharField("банк", max_length=200, blank=True)
    # Серія ТТН вантажовідправника (рішення 30.12.2026, хвиля 5): номер «<префікс>-<рік>-<6 цифр>»,
    # напр. ПКХП-2027-000123. Префікс і початковий номер змінює адміністратор компанії; порожній префікс
    # заповнюється з назви при першій ТТН (ttn_series_prefix). Лічильник — trips.TtnCounter.
    ttn_prefix = models.CharField(
        "префікс серії ТТН", max_length=10, blank=True, validators=[validate_ttn_prefix],
        help_text="Великі літери й цифри, напр. «ПКХП». Порожньо — з назви компанії",
    )
    ttn_start_number = models.PositiveIntegerField(
        "початковий номер ТТН", default=1,
        help_text="З якого номера почати серію (напр. продовжити паперову нумерацію). Діє, якщо більший за "
                  "останній виданий номер року",
    )

    is_customer = models.BooleanField("замовник", default=False)
    is_carrier = models.BooleanField("перевізник", default=False)
    is_shipper = models.BooleanField("вантажовідправник", default=False)
    is_consignee = models.BooleanField("вантажоодержувач", default=False)

    accreditation = models.PositiveSmallIntegerField(
        "акредитація", choices=Accreditation.choices, default=Accreditation.NONE
    )
    # Блокування оператором (ОП-2): працівники бачать кабінет, але нічого не змінюють і не торгують.
    # Історія блокувань і розблокувань — у журналі дій (audit).
    blocked_at = models.DateTimeField("заблоковано", null=True, blank=True, db_index=True)
    blocked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто заблокував",
    )
    block_reason = models.CharField("причина блокування", max_length=300, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    updated_at = models.DateTimeField("змінено", auto_now=True)

    class Meta:
        verbose_name = "компанія"
        verbose_name_plural = "компанії"
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(is_customer=True) | Q(is_carrier=True) | Q(is_shipper=True) | Q(is_consignee=True),
                name="company_has_role",
                violation_error_message="Позначте хоча б одну роль компанії.",
            ),
            # номер ТТН унікальний на платформі — тож і префікс серії (хвиля 5)
            models.UniqueConstraint(
                fields=["ttn_prefix"], condition=~Q(ttn_prefix=""), name="company_ttn_prefix_unique",
                violation_error_message="Такий префікс серії ТТН уже має інша компанія. Оберіть інший.",
            ),
        ]

    def __str__(self):
        if self.legal_form == self.LegalForm.FOP:
            return f"ФОП {self.name}"
        return f"{self.legal_form} «{self.name}»"

    def suggest_ttn_prefix(self) -> str:
        """Префікс серії ТТН за замовчуванням: перші літери слів назви, абревіатури — повністю
        («Придніпровський КХП» → ПКХП, «Нива Полтавщини» → НП). Зайнятий — з цифрами коду ЄДРПОУ."""
        words = [w for w in re.split(r"[\s\-–—«»\"'’.,()]+", self.name or "") if w]
        base = "".join(w if (len(w) > 1 and w.isupper()) else w[0].upper() for w in words)
        base = re.sub(r"[^A-ZА-ЯІЇЄҐ0-9]", "", base)[:6] or "ТТН"
        taken = Company.objects.exclude(pk=self.pk).exclude(ttn_prefix="")
        for candidate in (base, *(base + (self.code or "")[-n:] for n in (2, 3, 4, 6, 8))):
            candidate = candidate[:10]
            if not taken.filter(ttn_prefix=candidate).exists():
                return candidate
        return (base[:2] + (self.code or ""))[:10]

    def ttn_series_prefix(self) -> str:
        """Префікс серії ТТН; порожній — підбирається з назви й зберігається (один раз)."""
        if not self.ttn_prefix:
            self.ttn_prefix = self.suggest_ttn_prefix()
            Company.objects.filter(pk=self.pk, ttn_prefix="").update(ttn_prefix=self.ttn_prefix)
            self.refresh_from_db(fields=["ttn_prefix"])
        return self.ttn_prefix

    @property
    def is_blocked(self) -> bool:
        return self.blocked_at is not None

    @property
    def roles(self) -> list[str]:
        flags = [
            (self.is_customer, "замовник"),
            (self.is_carrier, "перевізник"),
            (self.is_shipper, "вантажовідправник"),
            (self.is_consignee, "вантажоодержувач"),
        ]
        return [label for on, label in flags if on]


class Membership(models.Model):
    """Користувач у компанії з посадою (С-2). Одна людина — одна компанія (рішення 28.12.2026)."""

    class Position(models.TextChoices):
        DIRECTOR = "director", "Керівник"
        LOGIST = "logist", "Логіст"
        ACCOUNTANT = "accountant", "Бухгалтер"
        DISPATCHER = "dispatcher", "Диспетчер"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships",
        verbose_name="користувач",
    )
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="memberships", verbose_name="компанія"
    )
    position = models.CharField("посада", max_length=20, choices=Position.choices)
    is_admin = models.BooleanField(
        "адміністратор компанії", default=False,
        help_text="Може запрошувати колег і змінювати їхні права",
    )
    can_sign = models.BooleanField(
        "має право підпису", default=False,
        help_text="Логіст підписує договір-заявку лише з цією позначкою (ставить адміністратор компанії). "
                  "Керівник підписує завжди.",
    )
    is_active = models.BooleanField("доступ активний", default=True)
    created_at = models.DateTimeField("додано", auto_now_add=True)

    class Meta:
        verbose_name = "працівник компанії"
        verbose_name_plural = "працівники компанії"
        ordering = ["company__name", "user__last_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"], name="one_company_per_user",
                violation_error_message="Цей користувач уже працює в іншій компанії. Одна людина — одна "
                                        "компанія: спершу приберіть його з попередньої.",
            ),
        ]

    def __str__(self):
        return f"{self.user} — {self.get_position_display()}, {self.company}"


class Invitation(models.Model):
    """Запрошення колеги в компанію (С-2) за e-mail.

    Як і посилання водія, саме посилання не зберігаємо — лише відбиток SHA-256. Адміністратор
    бачить посилання один раз, при створенні; воно діє 7 днів.
    """

    VALID_DAYS = 7

    email = models.EmailField("e-mail")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="invitations", verbose_name="компанія")
    position = models.CharField("посада", max_length=20, choices=Membership.Position.choices)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто запросив",
    )
    token_hash = models.CharField("відбиток посилання", max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    expires_at = models.DateTimeField("діє до")
    accepted_at = models.DateTimeField("прийнято", null=True, blank=True)
    revoked_at = models.DateTimeField("відкликано", null=True, blank=True)

    class Meta:
        verbose_name = "запрошення колеги"
        verbose_name_plural = "запрошення колег"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.email} → {self.company}"

    @property
    def status(self) -> str:
        if self.accepted_at:
            return "accepted"
        if self.revoked_at:
            return "revoked"
        if self.expires_at <= timezone.now():
            return "expired"
        return "pending"

    @property
    def status_display(self) -> str:
        return {"accepted": "прийнято", "revoked": "відкликано", "expired": "термін минув",
                "pending": "чекає"}[self.status]

    @staticmethod
    def hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def issue(cls, company: Company, email: str, position: str, user=None) -> tuple["Invitation", str]:
        """Нове запрошення; попередні нерозглянуті запрошення цієї пошти в компанію перестають діяти.
        Повертає запрошення й секретну частину посилання."""
        now = timezone.now()
        cls.objects.filter(company=company, email__iexact=email, accepted_at=None, revoked_at=None).update(revoked_at=now)
        token = secrets.token_urlsafe(24)
        inv = cls.objects.create(
            company=company, email=email, position=position, invited_by=user,
            token_hash=cls.hash(token), expires_at=now + timedelta(days=cls.VALID_DAYS),
        )
        return inv, token

    @classmethod
    def find(cls, token: str):
        """Чинне запрошення за посиланням або None (прийняте, відкликане чи прострочене — теж None)."""
        if not token or len(token) > 64:
            return None
        inv = cls.objects.select_related("company", "invited_by").filter(token_hash=cls.hash(token)).first()
        return inv if inv and inv.status == "pending" else None


class CompanyDocument(models.Model):
    """Документ компанії для акредитації (ОП-1): скан-копія, яку перевіряє оператор."""

    class Kind(models.TextChoices):
        EDR = "edr", "Виписка з ЄДР"
        LICENSE = "license", "Ліцензія на перевезення вантажів"
        LIABILITY = "liability", "Поліс страхування відповідальності перевізника"
        CARGO_INSURANCE = "cargo_insurance", "Поліс страхування вантажу"
        AUTHORITY = "authority", "Статут або довіреність підписанта"
        OTHER = "other", "Інший документ"

    class Status(models.TextChoices):
        PENDING = "pending", "На перевірці"
        APPROVED = "approved", "Перевірено"
        REJECTED = "rejected", "Відхилено"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="documents", verbose_name="компанія")
    kind = models.CharField("документ", max_length=20, choices=Kind.choices)
    number = models.CharField("номер", max_length=60, blank=True)
    valid_to = models.DateField("діє до", null=True, blank=True)
    file = models.FileField("скан-копія", upload_to="companies/docs/", validators=[validate_scan])
    status = models.CharField("стан", max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    review_note = models.CharField(
        "коментар оператора", max_length=300, blank=True, help_text="Обов'язково, якщо документ відхилено",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="завантажив",
    )
    uploaded_at = models.DateTimeField("завантажено", auto_now_add=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="перевірив",
    )
    reviewed_at = models.DateTimeField("перевірено", null=True, blank=True)

    class Meta:
        verbose_name = "документ компанії"
        verbose_name_plural = "документи компаній"
        ordering = ["uploaded_at"]

    def __str__(self):
        return f"{self.get_kind_display()}{f' № {self.number}' if self.number else ''} — {self.company}"
