"""Рахунок на послуги платформи виставляється автоматично, щойно рейс доставлено (вага на вивантаженні відома).
Рахунок і акт на фрахт формує перевізник із вибраних ТТН (billing/freight_bills.py)."""

import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from trips.models import Trip

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Trip, dispatch_uid="billing_issue_invoices")
def issue_on_delivery(sender, instance: Trip, created, update_fields=None, raw=False, **kwargs):
    if raw or instance.status != Trip.Status.DELIVERED:
        return
    if update_fields is not None and "status" not in update_fields:
        return
    from .invoices import issue_invoices

    try:
        with transaction.atomic():  # помилка рахунку не зриває приймання рейсу
            issue_invoices(instance)
    except Exception:  # noqa: BLE001 — рахунок довиставиться при першому перегляді
        logger.exception("Не вдалося виставити рахунки за рейсом %s", instance.pk)
