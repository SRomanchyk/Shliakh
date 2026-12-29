"""Пропозиція складу змінити маршрут рейсу (docs/exception-processes.md, розділ 2.2; рішення 29.12.2026).

Одержувач чи відправник не подає запит перевізнику сам — він сторона договору лише з замовником.
Кнопкою «Запропонувати переадресацію» склад пропонує замовнику іншу точку (й, можливо, іншого
одержувача) з причиною; замовник отримує сповіщення з посиланням і одним натиском відкриває форму
«Змінити маршрут» з підставленими даними. Запит перевізнику (TripChangeRequest) подає вже замовник.
"""

from django.conf import settings
from django.db import models

from .models import Trip, TripChangeRequest


class TripRouteProposal(models.Model):
    class Side(models.TextChoices):
        SHIPPER = "shipper", "Вантажовідправник"
        CONSIGNEE = "consignee", "Вантажоодержувач"

    class State(models.TextChoices):
        OPEN = "open", "Чекає рішення замовника"
        USED = "used", "Замовник надіслав запит перевізнику"
        DISMISSED = "dismissed", "Замовник відхилив"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="route_proposals", verbose_name="рейс")
    company = models.ForeignKey("companies.Company", on_delete=models.PROTECT, related_name="+",
                                verbose_name="хто пропонує (компанія)")
    side = models.CharField("роль у рейсі", max_length=10, choices=Side.choices)
    proposed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+", verbose_name="хто запропонував")
    kind = models.CharField("вид зміни", max_length=10,
                            choices=[c for c in TripChangeRequest.Kind.choices
                                     if c[0] in TripChangeRequest.ROUTE_KINDS])
    stage = models.CharField("що змінюється", max_length=10, choices=TripChangeRequest.Stage.choices)
    new_point = models.ForeignKey("points.Point", on_delete=models.PROTECT, related_name="+",
                                  verbose_name="запропонована точка")
    new_consignee = models.ForeignKey("companies.Company", on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="+", verbose_name="запропонований одержувач")
    reason = models.CharField("причина", max_length=500)
    created_at = models.DateTimeField("запропоновано", auto_now_add=True)

    state = models.CharField("стан", max_length=10, choices=State.choices, default=State.OPEN)
    request = models.ForeignKey(TripChangeRequest, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="proposals", verbose_name="запит перевізнику")
    answered_at = models.DateTimeField("рішення замовника", null=True, blank=True)
    answered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+", verbose_name="хто вирішив")
    answer_note = models.CharField("коментар замовника", max_length=500, blank=True)

    class Meta:
        verbose_name = "пропозиція змінити маршрут"
        verbose_name_plural = "пропозиції змінити маршрут"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.get_kind_display()} рейсу {self.trip.ttn_number}: пропонує {self.company}"

    @property
    def is_open(self) -> bool:
        return self.state == self.State.OPEN
