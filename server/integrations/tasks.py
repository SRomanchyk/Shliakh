"""Фонові задачі інтеграцій (Celery). Без Redis задачі виконуються одразу (CELERY_TASK_ALWAYS_EAGER)."""

from celery import shared_task


@shared_task(name="integrations.tasks.send_webhooks")
def send_webhooks() -> dict:
    """Відправити події з черги, яким настав час. Поки INTEGRATION_WEBHOOKS_ENABLED=False — нічого не шле.
    У розкладі (CELERY_BEAT_SCHEDULE) — лише з увімкненою відправкою; без Redis — команда send_webhooks."""
    from .webhooks import send_due

    return send_due()
