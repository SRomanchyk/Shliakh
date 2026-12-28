"""Блокування користувача оператором (ОП-2). Усе пишеться в журнал (ОП-5).

Заблокований користувач не може ввійти: разом із позначкою вимикаємо `is_active`, тож Django
не впускає його ні в кабінет, ні в адмінку, а відкриті сесії перестають діяти з наступного запиту.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import log


def _company(user):
    m = user.memberships.select_related("company").first()
    return m.company if m else None


def _reason(text: str, what: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ValidationError(f"Вкажіть причину {what}: вона лишиться в журналі.")
    return text[:300]


@transaction.atomic
def block_user(target, reason: str, by):
    reason = _reason(reason, "блокування")
    if by is not None and target.pk == by.pk:
        raise ValidationError("Не можна заблокувати власний обліковий запис.")
    target.blocked_at, target.blocked_by, target.block_reason = timezone.now(), by, reason
    target.is_active = False
    target.save(update_fields=["blocked_at", "blocked_by", "block_reason", "is_active"])
    log(by, "user_blocked", target, f"Користувача {target.email} заблоковано оператором. Причина: {reason}",
        company=_company(target))
    return target


@transaction.atomic
def unblock_user(target, reason: str, by):
    reason = _reason(reason, "розблокування")
    was = target.block_reason
    target.blocked_at, target.blocked_by, target.block_reason = None, None, ""
    target.is_active = True
    target.save(update_fields=["blocked_at", "blocked_by", "block_reason", "is_active"])
    log(by, "user_unblocked", target,
        f"Користувача {target.email} розблоковано. Причина: {reason}{f' (було заблоковано: {was})' if was else ''}",
        company=_company(target))
    return target


def blocked_notice(user) -> str:
    return f"Обліковий запис заблоковано оператором платформи: {user.block_reason}. Зверніться до оператора."
