"""Збережений пошук перевізника на ринку (розрив 7 у docs/roles-by-participant.md).

Перевізник налаштовує фільтри «Доступних замовлень» (область завантаження, радіус, вантаж, кузов…)
і зберігає їх. Якщо ввімкнено «Сповіщати», нове опубліковане замовлення, що підходить під фільтри,
дає сповіщення в кабінеті й на e-mail саме цьому працівникові (market/services.py).
"""

from django.conf import settings
from django.db import models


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
