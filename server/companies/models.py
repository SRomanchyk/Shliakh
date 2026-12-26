from django.conf import settings
from django.db import models
from django.db.models import Q

from .validators import validate_company_code, validate_scan, validate_ua_iban, validate_vat_number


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

    is_customer = models.BooleanField("замовник", default=False)
    is_carrier = models.BooleanField("перевізник", default=False)
    is_shipper = models.BooleanField("вантажовідправник", default=False)
    is_consignee = models.BooleanField("вантажоодержувач", default=False)

    accreditation = models.PositiveSmallIntegerField(
        "акредитація", choices=Accreditation.choices, default=Accreditation.NONE
    )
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
        ]

    def __str__(self):
        if self.legal_form == self.LegalForm.FOP:
            return f"ФОП {self.name}"
        return f"{self.legal_form} «{self.name}»"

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
    """Користувач у компанії з посадою (С-2). Людина може працювати в кількох компаніях."""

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
    is_active = models.BooleanField("доступ активний", default=True)
    created_at = models.DateTimeField("додано", auto_now_add=True)

    class Meta:
        verbose_name = "працівник компанії"
        verbose_name_plural = "працівники компанії"
        ordering = ["company__name", "user__last_name"]
        constraints = [
            models.UniqueConstraint(fields=["user", "company"], name="unique_user_company"),
        ]

    def __str__(self):
        return f"{self.user} — {self.get_position_display()}, {self.company}"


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
