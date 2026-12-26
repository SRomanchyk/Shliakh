"""Журнал дій (ОП-5): хто, що і коли змінив на платформі. Записи не змінюються й не видаляються."""

from django.conf import settings
from django.db import models


class AuditEntry(models.Model):
    at = models.DateTimeField("коли", auto_now_add=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="хто",
    )
    company = models.ForeignKey(
        "companies.Company", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="компанія", help_text="Чиїх даних стосується",
    )
    action = models.CharField("дія", max_length=40, db_index=True)
    object_type = models.CharField("об'єкт", max_length=60, blank=True)
    object_id = models.CharField("id об'єкта", max_length=40, blank=True)
    object_repr = models.CharField("назва об'єкта", max_length=200, blank=True)
    message = models.TextField("що сталося")

    class Meta:
        verbose_name = "запис журналу"
        verbose_name_plural = "журнал дій"
        ordering = ["-at", "-id"]

    def __str__(self):
        return f"{self.at:%d.%m.%Y %H:%M} {self.message}"
