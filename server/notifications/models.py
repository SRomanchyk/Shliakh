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
        # карта замовлень: нове замовлення за збереженим пошуком перевізника (market/services.py)
        MARKET_MATCH = "market_match", "Нове замовлення за пошуком"
        # карта: координати й відгуки — перевізник залишив відгук про замовника (api/customer_review_views.py)
        CUSTOMER_REVIEW = "customer_review", "Відгук про замовника"
        # хвиля 4 (погоджене): зміна вікна завантаження замовником; відгук замовника про перевізника
        ORDER_WINDOW = "order_window", "Вікно завантаження змінено"
        CARRIER_REVIEW = "carrier_review", "Відгук про перевізника"
        # хвиля 5: узгодження договору-заявки до підпису (api/contract_views.py)
        CONTRACT_PROPOSED = "contract_proposed", "Договір-заявка: пропозиція змін"
        CONTRACT_DECIDED = "contract_decided", "Договір-заявка: рішення щодо змін"
        # коригування рахунків (хвиля 6): коригування до рахунку на фрахт чи послуги платформи (billing/corrections.py)
        INVOICE_CORRECTION = "invoice_correction", "Коригування рахунку"
        # місячний акт платформи (billing/statements.py): акт за місяць виставлено
        PLATFORM_ACT = "platform_act", "Акт послуг платформи"
        # рахунок і акт на фрахт з вибраних ТТН (billing/freight_bills.py): сформовано, підписано, зауваження, анульовано
        FREIGHT_BILL = "freight_bill", "Рахунок і акт на фрахт"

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


# --- Push водію (рішення 29.12.2026): сповіщення на сторінці водія й web push на телефон ----------------

class DriverNotice(models.Model):
    """Сповіщення водію: банер на сторінці водія і push на телефон (notifications/driver.py → notify_driver).

    Водій — не користувач кабінету, тож це окрема модель, а не Notification. Вид — вільний рядок: його дають
    модулі, що надсилають сповіщення (рейс призначено, скасовано, заміна екіпажу, «заїжджайте» з черги…)."""

    driver = models.ForeignKey("fleet.Driver", on_delete=models.CASCADE, related_name="notices", verbose_name="водій")
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, null=True, blank=True, related_name="driver_notices",
                             verbose_name="рейс")
    kind = models.CharField("вид", max_length=30)
    text = models.CharField("текст", max_length=300)
    url = models.CharField("сторінка водія", max_length=200, blank=True,
                           help_text="Адреса в межах сторінок водія /d/…; порожньо — головна сторінка водія")
    sound = models.BooleanField("зі звуком", default=False, help_text="Терміново: звуковий сигнал і вібрація")
    created_at = models.DateTimeField("створено", auto_now_add=True)
    read_at = models.DateTimeField("прочитано", null=True, blank=True)
    pushed = models.PositiveSmallIntegerField("доставлено push на пристроїв", default=0)

    class Meta:
        verbose_name = "сповіщення водію"
        verbose_name_plural = "сповіщення водіям"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["driver", "read_at"], name="drv_notice_unread")]

    def __str__(self):
        return f"{self.driver}: {self.text[:60]}"


class DriverPushSubscription(models.Model):
    """Підписка браузера водія на web push (сторінка водія, додана на головний екран).

    Діє, лише доки діє той самий вхід водія: access_hash — відбиток посилання на момент підписки. Новий вхід
    (нове посилання чи код з SMS) змінює відбиток у DriverAccess — підписки старого телефона вимикаються."""

    access = models.ForeignKey("fleet.DriverAccess", on_delete=models.CASCADE, related_name="push_subscriptions",
                               verbose_name="доступ водія")
    access_hash = models.CharField("відбиток входу", max_length=64, editable=False)
    endpoint = models.URLField("адреса push-сервісу", max_length=600, unique=True)
    p256dh = models.CharField("ключ браузера", max_length=120)
    auth = models.CharField("секрет браузера", max_length=40)
    user_agent = models.CharField("браузер", max_length=200, blank=True)
    is_active = models.BooleanField("діє", default=True)
    disabled_reason = models.CharField("чому вимкнено", max_length=100, blank=True)
    failures = models.PositiveSmallIntegerField("збоїв поспіль", default=0)
    created_at = models.DateTimeField("створено", auto_now_add=True)
    last_success_at = models.DateTimeField("востаннє доставлено", null=True, blank=True)

    class Meta:
        verbose_name = "push-підписка водія"
        verbose_name_plural = "push-підписки водіїв"

    def __str__(self):
        return f"{self.access.driver} — {'діє' if self.is_active else 'вимкнено'}"


class VapidKey(models.Model):
    """Ключі VAPID (RFC 8292) для web push — один запис на всю платформу. Створюється сам при першому
    використанні (notifications/webpush.py). Приватний ключ не показується ні в адмінці, ні в журналі.
    Заміна ключа вимикає всі наявні підписки (браузери прив'язані до публічного ключа)."""

    private_pem = models.TextField("приватний ключ (PEM)", editable=False)
    public_key = models.CharField("публічний ключ (base64url)", max_length=100, editable=False)
    created_at = models.DateTimeField("створено", auto_now_add=True)

    class Meta:
        verbose_name = "ключ VAPID"
        verbose_name_plural = "ключі VAPID"

    def __str__(self):
        return f"VAPID від {self.created_at:%d.%m.%Y}"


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
        # місячний акт платформи: зауваження замовника до акта (billing/statements.py)
        PLATFORM_ACT = "platform_act", "Зауваження до акта послуг платформи"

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
