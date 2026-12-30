"""Фундамент зв'язку з обліковими системами клієнтів (BAS/1С, M.E.Doc, Odoo, SAP, власні ERP).

Рішення 30.12.2026: інтеграції з обліковими системами зараз не підключаємо, а лише закладаємо основу,
щоб потім підключити без перебудови. Платформа від жодної ERP не залежить. Тут три речі:

* ``ExternalRef`` — зовнішній код запису: компанія зіставляє наш рейс, рахунок чи контрагента зі своїм
  кодом в обліковій системі;
* ``ApiKey`` — ключ API компанії: облікова система сама забирає дані компанії (лише читання) через
  ``/api/v1/…`` (integrations/api_v1.py). У базі — лише відбиток ключа, як у посилання водію;
* ``WebhookSubscription`` і ``WebhookDelivery`` — події для зовнішніх систем: підписка компанії й черга
  відправлень (outbox). Відправку HTTP за замовчуванням вимкнено (``INTEGRATION_WEBHOOKS_ENABLED``).

Опис формату — docs/integrations.md, розділ «Облікові системи».
"""

import base64
import hashlib
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class System(models.TextChoices):
    """Облікова система клієнта, для якої зберігається код."""

    BAS = "bas", "BAS / 1С"
    MEDOC = "medoc", "M.E.Doc"
    ODOO = "odoo", "Odoo"
    SAP = "sap", "SAP"
    OTHER = "other", "Інша (власна ERP)"


class ObjectType(models.TextChoices):
    """Які наші записи можна зіставити зі своїми кодами. Акт приймання — це рейс (id рейсу): акт
    підписує одержувач на тій самій ТТН."""

    ORDER = "order", "Замовлення"
    TRIP = "trip", "Рейс (ТТН)"
    INVOICE = "invoice", "Рахунок"
    ACT = "act", "Акт приймання"
    COMPANY = "company", "Контрагент"
    POINT = "point", "Точка завантаження чи вивантаження"
    TRACTOR = "tractor", "Тягач"
    TRAILER = "trailer", "Причіп"
    DRIVER = "driver", "Водій"


class ExternalRef(models.Model):
    """Код нашого запису в обліковій системі компанії. Кожна компанія бачить лише свої коди: той самий
    рейс у замовника й у перевізника може мати різні коди в їхніх BAS."""

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="external_refs",
                                verbose_name="компанія")
    system = models.CharField("облікова система", max_length=10, choices=System.choices)
    object_type = models.CharField("тип запису", max_length=10, choices=ObjectType.choices)
    object_id = models.PositiveBigIntegerField("id запису на платформі")
    external_code = models.CharField("код в обліковій системі", max_length=100)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто додав")
    created_at = models.DateTimeField("додано", auto_now_add=True)

    class Meta:
        verbose_name = "зовнішній код"
        verbose_name_plural = "зовнішні коди записів"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "system", "object_type", "object_id"],
                                    name="extref_one_code_per_object",
                                    violation_error_message="Для цього запису код у цій системі вже є."),
            models.UniqueConstraint(fields=["company", "system", "object_type", "external_code"],
                                    name="extref_code_unique",
                                    violation_error_message="Цей код уже прив'язано до іншого запису."),
        ]

    def __str__(self):
        return f"{self.get_object_type_display()} {self.object_id} → {self.get_system_display()} «{self.external_code}»"


class ApiKey(models.Model):
    """Ключ API компанії для її облікової системи. Сам ключ показується один раз при створенні;
    у базі — лише відбиток (SHA-256) і перші символи, щоб людина впізнала ключ у списку."""

    class Scope(models.TextChoices):
        READ = "read", "Лише читання"

    PREFIX = "shl_"

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="api_keys",
                                verbose_name="компанія")
    name = models.CharField("назва", max_length=100, help_text="Напр. «BAS Бухгалтерія, головний офіс»")
    scope = models.CharField("права", max_length=10, choices=Scope.choices, default=Scope.READ)
    key_prefix = models.CharField("початок ключа", max_length=16, editable=False)
    key_hash = models.CharField("відбиток ключа", max_length=64, unique=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто створив")
    created_at = models.DateTimeField("створено", auto_now_add=True)
    last_used_at = models.DateTimeField("востаннє використано", null=True, blank=True, editable=False)
    revoked_at = models.DateTimeField("відкликано", null=True, blank=True, editable=False)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", editable=False, verbose_name="хто відкликав")

    class Meta:
        verbose_name = "ключ API компанії"
        verbose_name_plural = "ключі API компаній"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.name} ({self.key_prefix}…)"

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    @staticmethod
    def hash(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    @classmethod
    def issue(cls, company, name: str, user=None) -> tuple["ApiKey", str]:
        """Створити ключ. Повертає (запис, сам ключ) — ключ більше ніде не зберігається."""
        key = cls.PREFIX + secrets.token_urlsafe(32)
        obj = cls.objects.create(company=company, name=name, key_prefix=key[:12], key_hash=cls.hash(key),
                                 created_by=user if getattr(user, "is_authenticated", False) else None)
        return obj, key

    @classmethod
    def find(cls, key: str) -> "ApiKey | None":
        """Діючий ключ за його текстом (відкликаний — None)."""
        if not key or not key.startswith(cls.PREFIX):
            return None
        return cls.objects.select_related("company").filter(key_hash=cls.hash(key), revoked_at__isnull=True).first()


# --- Події для зовнішніх систем ----------------------------------------------------------------

class Event(models.TextChoices):
    ORDER_PUBLISHED = "order.published", "Замовлення опубліковано"
    ORDER_COMPLETED = "order.completed", "Замовлення виконано"
    ORDER_CANCELLED = "order.cancelled", "Замовлення скасовано"
    TRIP_STATUS = "trip.status_changed", "Рейс змінив статус"
    TRIP_WEIGHT = "trip.weight_recorded", "Внесено вагу за талоном"
    INVOICE_ISSUED = "invoice.issued", "Рахунок виставлено"
    ACT_SIGNED = "act.signed", "Акт приймання підписано"


def _fernet():
    """Шифр для секретів підписок. Ключ виводиться з SECRET_KEY: копія бази без налаштувань сервера
    секретів не розкриває. Якщо SECRET_KEY змінити, старі секрети не розшифруються — тоді компанія
    створює новий секрет у кабінеті."""
    from cryptography.fernet import Fernet

    key = hashlib.sha256(f"shliakh-webhook-secret:{settings.SECRET_KEY}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


class WebhookSubscription(models.Model):
    """Підписка компанії на події: куди (https-адреса її системи) і які події слати. Кожне відправлення
    підписується HMAC-SHA256 секретом підписки (заголовок X-Shliakh-Signature)."""

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="webhooks",
                                verbose_name="компанія")
    url = models.URLField("адреса (https)", max_length=500)
    events = models.JSONField("події", default=list, help_text="Список кодів подій, напр. [\"trip.status_changed\"]")
    secret_encrypted = models.TextField("секрет (зашифровано)", editable=False)
    secret_hint = models.CharField("початок секрету", max_length=12, editable=False)
    is_active = models.BooleanField("увімкнено", default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", verbose_name="хто створив")
    created_at = models.DateTimeField("створено", auto_now_add=True)
    updated_at = models.DateTimeField("змінено", auto_now=True)

    class Meta:
        verbose_name = "підписка на події"
        verbose_name_plural = "підписки на події (вебхуки)"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.company}: {self.url}"

    def set_new_secret(self) -> str:
        """Новий секрет: зберігається зашифрованим, повертається один раз для показу людині."""
        secret = "whsec_" + secrets.token_urlsafe(32)
        self.secret_encrypted = _fernet().encrypt(secret.encode()).decode()
        self.secret_hint = secret[:10]
        return secret

    def secret(self) -> str:
        return _fernet().decrypt(self.secret_encrypted.encode()).decode()

    def wants(self, event: str) -> bool:
        return self.is_active and event in (self.events or [])


class WebhookDelivery(models.Model):
    """Одне відправлення події (outbox). Пишеться в тій самій базі після успішного запису угоди;
    відправник (integrations/webhooks.py) забирає «очікує» з настанням next_attempt_at."""

    class State(models.TextChoices):
        PENDING = "pending", "Очікує відправки"
        SENT = "sent", "Доставлено"
        FAILED = "failed", "Не доставлено (спроби вичерпано)"

    subscription = models.ForeignKey(WebhookSubscription, on_delete=models.CASCADE, related_name="deliveries",
                                     verbose_name="підписка")
    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="+",
                                verbose_name="компанія")
    event_id = models.UUIDField("id події", default=uuid.uuid4, editable=False, db_index=True)
    event = models.CharField("подія", max_length=40, choices=Event.choices)
    payload = models.JSONField("дані")
    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.PENDING)
    attempts = models.PositiveSmallIntegerField("спроб", default=0)
    next_attempt_at = models.DateTimeField("наступна спроба", default=timezone.now)
    last_status = models.PositiveSmallIntegerField("код відповіді", null=True, blank=True)
    last_error = models.CharField("остання помилка", max_length=500, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    sent_at = models.DateTimeField("доставлено", null=True, blank=True)

    class Meta:
        verbose_name = "відправлення події"
        verbose_name_plural = "відправлення подій (outbox)"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["state", "next_attempt_at"], name="webhook_due_idx")]

    def __str__(self):
        return f"{self.get_event_display()} → {self.subscription.url} ({self.get_state_display()})"
