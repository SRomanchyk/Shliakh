"""Хто користувався точкою в замовленнях — лишається з нею пов'язаним (Д-1)."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import PointLink


@receiver(post_save, sender="orders.Order", dispatch_uid="points_link_order_parties")
def link_order_parties(sender, instance, raw=False, **kwargs):
    if raw:  # завантаження фікстур
        return
    for point_id, company_id in (
        (instance.loading_point_id, instance.shipper_id),
        (instance.unloading_point_id, instance.consignee_id),
        (instance.loading_point_id, instance.customer_id),
        (instance.unloading_point_id, instance.customer_id),
    ):
        if point_id and company_id:
            PointLink.objects.get_or_create(point_id=point_id, company_id=company_id,
                                            defaults={"source": PointLink.Source.ORDER})
