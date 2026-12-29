"""Кроки рейсу → черга. Записи черги зводяться з рейсом після кожного збереження рейсу, що зачіпає кроки
(статус, прибуття, виїзд, приймання). Так «Я на місці» з будь-якого місця (водій, кабінет відправника чи
одержувача, адмінка, демо-дані) реєструє машину в черзі без змін у trips/services.py."""

from django.db.models.signals import post_save
from django.dispatch import receiver

# Поля рейсу, від яких залежить черга. Збереження лише ETA (кожна GPS-точка) чергу не чіпає.
RELEVANT = {"status", "arrived_loading_at", "departed_loading_at", "arrived_unloading_at", "delivered_at"}


@receiver(post_save, sender="trips.Trip", dispatch_uid="queues_sync_trip")
def sync_queue(sender, instance, created=False, raw=False, update_fields=None, **kwargs):
    if raw:
        return
    if update_fields is not None and not (set(update_fields) & RELEVANT):
        return
    from .services import sync_trip

    sync_trip(instance)
