"""Сповіщення (С-4): notify() створює сповіщення в кабінеті й надсилає листи.

Лист іде після успішного завершення транзакції (transaction.on_commit): якщо дія відкотилася,
листа немає. Збій пошти лише записується в журнал сервера й ніколи не ламає саму дію.
"""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

from companies.models import Membership

from .models import Notification, NotificationSettings

logger = logging.getLogger(__name__)


def cabinet_url(link: str = "") -> str:
    """Повна адреса сторінки кабінету для листа. Адреса кабінетів — CABINET_URL або перше джерело
    з CSRF_TRUSTED_ORIGINS (там завжди адреса Next.js)."""
    base = getattr(settings, "CABINET_URL", "") or (settings.CSRF_TRUSTED_ORIGINS or ["http://localhost:3000"])[0]
    return f"{base.rstrip('/')}{link}"


def recipients(company, users=None, exclude=None):
    """Активні працівники компанії з активним обліковим записом. users — обмежити цими людьми."""
    qs = (Membership.objects.filter(company=company, is_active=True, user__is_active=True)
          .select_related("user").order_by("id"))
    if users is not None:
        qs = qs.filter(user__in=users)
    people = [m.user for m in qs]
    if exclude is not None and getattr(exclude, "pk", None):
        people = [u for u in people if u.pk != exclude.pk]
    return people


def notify(company, kind: str, text: str, link: str = "", users=None, exclude=None,
           urgent: bool = False) -> list[Notification]:
    """Сповістити працівників компанії. exclude — хто сам зробив дію (йому сповіщення не потрібне)."""
    if company is None:
        return []
    text = " ".join(str(text).split())[:300]
    created = Notification.objects.bulk_create([
        Notification(user=u, company=company, kind=kind, text=text, link=link[:200], urgent=urgent)
        for u in recipients(company, users, exclude)
    ])
    to_mail = [n.user for n in created if n.user.email and NotificationSettings.wants_email(n.user)]
    if to_mail:
        transaction.on_commit(lambda: _send_emails(to_mail, text, link, urgent))
    return created


def notify_companies(companies, kind: str, text: str, link: str = "", exclude=None,
                     urgent: bool = False) -> list[Notification]:
    """Кільком компаніям; компанія з кількома ролями (замовник і водночас відправник) — один раз."""
    seen, result = set(), []
    for c in companies:
        if c is None or c.pk in seen:
            continue
        seen.add(c.pk)
        result += notify(c, kind, text, link, exclude=exclude, urgent=urgent)
    return result


def _send_emails(users, text: str, link: str, urgent: bool) -> None:
    subject = f"{'⚠ ' if urgent else ''}{text[:90]}{'…' if len(text) > 90 else ''} — «Шлях»"
    body = (
        f"{text}\n\n"
        + (f"Відкрити в кабінеті: {cabinet_url(link)}\n\n" if link else "")
        + "Це автоматичне сповіщення платформи «Шлях». Вимкнути листи можна в кабінеті: "
        + f"{cabinet_url('/cabinet/notifications')}\n"
    )
    for user in users:  # кожному окремо: адреси колег одне одному не показуємо
        try:
            send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email])
        except Exception:  # noqa: BLE001 — сповіщення в кабінеті вже є; лист — не критично
            logger.exception("Не вдалося надіслати лист-сповіщення на %s", user.email)
