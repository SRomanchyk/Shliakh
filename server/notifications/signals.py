"""Рішення за спором оператор ухвалює в адмінці (trips/admin.py → trips.services.resolve_dispute).
Щоб не чіпати ці модулі, слухаємо збереження спору: стан став «вирішено» або «відхилено»."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from trips.models import Dispute

from . import events


@receiver(post_save, sender=Dispute, dispatch_uid="notifications_dispute_decided")
def dispute_decided(sender, instance: Dispute, created, update_fields=None, **kwargs):
    if created or not update_fields or "state" not in update_fields:
        return
    if instance.state in (Dispute.State.RESOLVED, Dispute.State.REJECTED):
        events.dispute_decided(instance)
