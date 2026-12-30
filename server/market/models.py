"""Збережений пошук перевізника на ринку (розрив 7 у docs/roles-by-participant.md).

Перевізник налаштовує фільтри «Доступних замовлень» (область завантаження, радіус, вантаж, кузов…)
і зберігає їх. Якщо ввімкнено «Сповіщати», нове опубліковане замовлення, що підходить під фільтри,
дає сповіщення в кабінеті й на e-mail саме цьому працівникові (market/services.py).
"""

import base64
import datetime
import hashlib
import hmac
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone


class SavedSearch(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="market_searches", verbose_name="працівник",
    )
    company = models.ForeignKey(
        "companies.Company", on_delete=models.CASCADE, related_name="market_searches", verbose_name="перевізник",
    )
    name = models.CharField("назва", max_length=100)
    params = models.JSONField("фільтри", default=dict, blank=True,
                              help_text="Ті самі параметри, що й у запиті «Доступних замовлень» (market/filters.py)")
    notify = models.BooleanField("сповіщати про нові замовлення", default=True)
    # Не частіше ніж раз на годину (порада 9 у roles-by-participant.md, погоджено 29.12.2026):
    # решта нових замовлень за годину накопичується й потрапляє в наступне сповіщення.
    last_notified_at = models.DateTimeField("останнє сповіщення", null=True, blank=True)
    pending = models.PositiveIntegerField("нових без сповіщення", default=0)
    pending_order = models.ForeignKey(
        "orders.Order", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="останнє нове замовлення без сповіщення",
    )
    created_at = models.DateTimeField("створено", auto_now_add=True)

    class Meta:
        verbose_name = "збережений пошук замовлень"
        verbose_name_plural = "збережені пошуки замовлень"
        ordering = ["name", "id"]
        indexes = [models.Index(fields=["notify"], name="market_search_notify")]

    def __str__(self):
        return f"{self.name} ({self.user})"


# --- Посилання на замовлення для знайомих перевізників (рішення 30.12.2026) -----------------------

def _share_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class OrderShareLink(models.Model):
    """Посилання на замовлення, яке замовник надсилає знайомим перевізникам (Viber, Telegram, e-mail).

    Замовлення при цьому все одно видно всім на карті й у «Доступних замовленнях»: посилання — лише
    швидкий шлях до нього, а не «приховане» замовлення.

    Два види:
    - звичайне — веде на замовлення, перевізник подає свою пропозицію звичайним шляхом. Одне діюче на
      замовлення; замовник може перевипустити його (старе перестає діяти);
    - особисте — з готовою ставкою й кількістю рейсів, за бажанням — для конкретної компанії (код ЄДРПОУ),
      зі строком дії. Перевізник натискає «Погоджуюсь» — і одразу є прийнята пропозиція й договір-заявка.
      Одноразове: після погодження більше не діє. Замовник може його відкликати.

    У базі — лише відбиток (sha256) секретної частини посилання, як у запрошенні колеги й посиланні водія.
    Особисте посилання показується повністю один раз — при створенні. Звичайне замовник може скопіювати
    будь-коли: його секрет виводиться з випадкової «солі» цього запису й SECRET_KEY сервера (HMAC), тож
    витік самої бази посилань не розкриває. Зміна SECRET_KEY робить старі звичайні посилання недійсними —
    тоді замовник перевипускає їх.
    """

    class Kind(models.TextChoices):
        OPEN = "open", "звичайне"
        PERSONAL = "personal", "особисте зі ставкою"

    # Строк особистого посилання: за замовчуванням і найбільший.
    DEFAULT_DAYS = 3
    MAX_DAYS = 30

    order = models.ForeignKey(
        "orders.Order", on_delete=models.CASCADE, related_name="share_links", verbose_name="замовлення",
    )
    kind = models.CharField("вид", max_length=8, choices=Kind.choices)
    token_hash = models.CharField("відбиток посилання", max_length=64, unique=True, editable=False)
    salt = models.CharField(
        "сіль звичайного посилання", max_length=40, blank=True, editable=False,
        help_text="Лише для звичайного посилання: з неї й SECRET_KEY сервер відновлює адресу для замовника",
    )
    # Особисте посилання: умови, на які перевізник погоджується одним натиском.
    rate = models.DecimalField(
        "ставка з ПДВ, грн", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="У тих самих одиницях, що й замовлення: за тонну або за рейс",
    )
    trips = models.PositiveSmallIntegerField("рейсів", null=True, blank=True)
    company_code = models.CharField(
        "для компанії (код ЄДРПОУ / РНОКПП)", max_length=10, blank=True,
        help_text="Порожньо — погодитися може будь-який перевізник, що відкриє посилання",
    )
    expires_at = models.DateTimeField("діє до", null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто видав",
    )
    created_at = models.DateTimeField("видано", auto_now_add=True)
    revoked_at = models.DateTimeField("відкликано", null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто відкликав",
    )
    accepted_at = models.DateTimeField("погоджено", null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто погодився",
    )
    accepted_company = models.ForeignKey(
        "companies.Company", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="перевізник, що погодився",
    )
    allocation = models.OneToOneField(
        "orders.Allocation", on_delete=models.SET_NULL, null=True, blank=True, related_name="share_link",
        verbose_name="договір-заявка",
    )

    class Meta:
        verbose_name = "посилання на замовлення"
        verbose_name_plural = "посилання на замовлення"
        ordering = ["-created_at", "-id"]
        constraints = [
            # Звичайне посилання — одне діюче на замовлення (перевипуск відкликає старе)
            models.UniqueConstraint(
                fields=["order"], condition=models.Q(kind="open", revoked_at__isnull=True),
                name="one_open_share_link_per_order",
            ),
        ]

    def __str__(self):
        return f"№{self.order.number}: {self.get_kind_display()} посилання"

    # ── Секрет посилання ──
    hash = staticmethod(_share_hash)

    @staticmethod
    def open_token(salt: str) -> str:
        """Секрет звичайного посилання: HMAC(SECRET_KEY, сіль) — 32 символи base64url."""
        digest = hmac.new(settings.SECRET_KEY.encode(), f"order-share:{salt}".encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest[:24]).decode().rstrip("=")

    @classmethod
    def issue_open(cls, order, user=None) -> tuple["OrderShareLink", str]:
        salt = secrets.token_urlsafe(18)
        token = cls.open_token(salt)
        link = cls.objects.create(order=order, kind=cls.Kind.OPEN, salt=salt, token_hash=cls.hash(token),
                                  created_by=user)
        return link, token

    @classmethod
    def issue_personal(cls, order, rate, trips, company_code="", days=DEFAULT_DAYS, user=None):
        token = secrets.token_urlsafe(24)
        link = cls.objects.create(
            order=order, kind=cls.Kind.PERSONAL, token_hash=cls.hash(token), rate=rate, trips=trips,
            company_code=company_code, expires_at=timezone.now() + datetime.timedelta(days=days), created_by=user,
        )
        return link, token

    @classmethod
    def find(cls, token: str):
        """Запис за посиланням (будь-якого стану) або None. Стан перевіряє той, хто викликає."""
        if not token or len(token) > 64:
            return None
        return (cls.objects.select_related("order__customer", "accepted_company")
                .filter(token_hash=cls.hash(token)).first())

    @property
    def token(self) -> str:
        """Секрет звичайного посилання (для замовника). Для особистого — порожньо: його не зберігаємо."""
        return self.open_token(self.salt) if self.kind == self.Kind.OPEN and self.salt else ""

    @property
    def path(self) -> str:
        return f"/o/{self.token}" if self.token else ""

    # ── Стан ──
    @property
    def status(self) -> str:
        if self.accepted_at:
            return "accepted"
        if self.revoked_at:
            return "revoked"
        if self.expires_at and self.expires_at <= timezone.now():
            return "expired"
        return "active"

    @property
    def status_display(self) -> str:
        return {"accepted": "погоджено", "revoked": "відкликано", "expired": "минув строк",
                "active": "діє"}[self.status]
