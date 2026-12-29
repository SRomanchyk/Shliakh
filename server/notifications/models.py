"""Сповіщення (С-4): у кабінеті (дзвіночок) і на e-mail.

Сповіщення адресоване конкретному працівникові компанії: кожен сам позначає своє прочитаним.
"""

from django.conf import settings
from django.db import models


class Notification(models.Model):
    class Kind(models.TextChoices):
        OFFER_NEW = "offer_new", "Нова пропозиція"
        OFFER_ACCEPTED = "offer_accepted", "Пропозицію прийнято"
        OFFER_REJECTED = "offer_rejected", "Пропозицію відхилено"
        CONTRACT_SIGNED = "contract_signed", "Договір-заявка"
        TRIP_ASSIGNED = "trip_assigned", "Рейс призначено"
        TRIP_PROGRESS = "trip_progress", "Перебіг рейсу"
        INCIDENT = "incident", "Інцидент у рейсі"
        DISPUTE_OPENED = "dispute_opened", "Відкрито спір"
        DISPUTE_DECIDED = "dispute_decided", "Рішення за спором"
        PAYMENT_RESERVED = "payment_reserved", "Резерв оплати"
        ORDER_CLOSED = "order_closed", "Замовлення закрито"
        ACCREDITATION = "accreditation", "Акредитація"
        DOCUMENT_REJECTED = "document_rejected", "Документ відхилено"
        REQUISITES_CHANGED = "requisites_changed", "Реквізити компанії змінено"
        REVIEW_REPLIED = "review_replied", "Відповідь на відгук"
        CHANGE_REQUESTED = "change_requested", "Запит на зміну рейсу"
        CHANGE_DECIDED = "change_decided", "Зміна рейсу: рішення"
        # документи ТЗ: строки, автоматичні позначки, скарги, рішення оператора
        FLEET_DOCS = "fleet_docs", "Документи автопарку"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications", verbose_name="кому",
    )
    company = models.ForeignKey(
        "companies.Company", on_delete=models.CASCADE, related_name="notifications", verbose_name="компанія",
    )
    kind = models.CharField("вид", max_length=20, choices=Kind.choices)
    text = models.CharField("текст", max_length=300)
    link = models.CharField("посилання в кабінеті", max_length=200, blank=True)
    urgent = models.BooleanField("термінове", default=False, help_text="ДТП, поломка: показується помітно")
    read_at = models.DateTimeField("прочитано", null=True, blank=True)
    created_at = models.DateTimeField("створено", auto_now_add=True)

    class Meta:
        verbose_name = "сповіщення"
        verbose_name_plural = "сповіщення"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "read_at"], name="notif_user_read")]

    def __str__(self):
        return f"{self.user}: {self.text[:60]}"


class NotificationSettings(models.Model):
    """Особисті налаштування сповіщень. Немає запису — листи надсилаються (типово «так»)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notification_settings",
        verbose_name="користувач",
    )
    email = models.BooleanField("надсилати на e-mail", default=True)

    class Meta:
        verbose_name = "налаштування сповіщень"
        verbose_name_plural = "налаштування сповіщень"

    def __str__(self):
        return f"{self.user}: e-mail {'так' if self.email else 'ні'}"

    @staticmethod
    def wants_email(user) -> bool:
        s = NotificationSettings.objects.filter(user=user).first()
        return s.email if s else True


# --- Документи ТЗ і черга оператора (розрив 11): сповіщення оператору платформи -------------------------

class OperatorAlert(models.Model):
    """Сповіщення оператору платформи: нова скарга, спір, документ на перевірку, автоматичне зауваження.

    Оператор не належить компанії, тому окремо від Notification. Список — в адмінці; лист — на OPERATOR_EMAILS
    (або всім операторам з e-mail, якщо список не задано)."""

    class Kind(models.TextChoices):
        FLEET_COMPLAINT = "fleet_complaint", "Скарга на документи ТЗ"
        FLEET_REPLY = "fleet_reply", "Відповідь перевізника на скаргу"
        FLEET_FLAGS = "fleet_flags", "Автоматичні зауваження до документів ТЗ"
        FLEET_DOCS = "fleet_docs", "Документи ТЗ на перевірку"
        SITE_REPORT = "site_report", "Скарга складу: машина не відповідає ТТН"
        DISPUTE = "dispute", "Спір"
        COMPANY_DOC = "company_doc", "Документ компанії на перевірку"

    kind = models.CharField("вид", max_length=20, choices=Kind.choices)
    text = models.CharField("текст", max_length=400)
    link = models.CharField("посилання в адмінці", max_length=200, blank=True)
    urgent = models.BooleanField("термінове", default=False)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    seen_at = models.DateTimeField("опрацьовано", null=True, blank=True)

    class Meta:
        verbose_name = "сповіщення оператору"
        verbose_name_plural = "сповіщення оператору"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.text[:80]
