"""Сигнали сповіщень.

Раніше тут слухали збереження спору, щоб сповістити про рішення оператора з адмінки. Тепер спір має
кілька кроків (відповідь сторони, передача оператору, рішення, прийняття, строки з фонової задачі), і
сповіщення надсилають самі сервіси спорів (trips/services.py → notifications.events.dispute_*).
"""

from django.db.models.signals import post_save
from django.dispatch import receiver

from fleet.models import DriverAccess


# push водію: новий вхід водія (нове посилання чи код з SMS) змінює відбиток у тому самому записі DriverAccess —
# підписки попереднього телефона вимикаються («один номер — один водій», рішення 28.12.2026)
@receiver(post_save, sender=DriverAccess, dispatch_uid="driver_push_disable_old_logins")
def _driver_new_login(sender, instance, update_fields=None, **kwargs):
    if update_fields is not None and "token_hash" not in update_fields:
        return  # звичайне «водій зайшов» (touch) — вхід той самий
    from .driver import disable_old_logins

    disable_old_logins(instance)
