from .models import AuditEntry


def log(user, action: str, obj=None, message: str = "", company=None) -> AuditEntry:
    """Записати дію в журнал. user може бути None (система, демо-команда)."""
    return AuditEntry.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        company=company,
        action=action,
        object_type=obj._meta.verbose_name if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        object_repr=str(obj)[:200] if obj is not None else "",
        message=message,
    )
