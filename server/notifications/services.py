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
    """Повна адреса сторінки кабінету для листа. Адреса кабінетів — SITE_URL (config/settings.py),
    та сама, що в листах підтвердження пошти й відновлення пароля."""
    base = getattr(settings, "SITE_URL", "") or "http://localhost:3000"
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


# --- Документи ТЗ і черга оператора (розрив 11) ----------------------------------------------------------

def operator_emails() -> list[str]:
    """Кому з операторів слати листи: OPERATOR_EMAILS або (якщо не задано) активним операторам (is_staff)."""
    from django.contrib.auth import get_user_model

    listed = [e for e in getattr(settings, "OPERATOR_EMAILS", []) if e]
    if listed:
        return listed
    return list(get_user_model().objects.filter(is_staff=True, is_active=True).exclude(email="")
                .order_by("id").values_list("email", flat=True))


def notify_operator(kind: str, text: str, link: str = "", urgent: bool = False):
    """Сповіщення оператору: запис у списку адмінки й лист (після успішної транзакції; збій пошти — лише в журнал)."""
    from .models import OperatorAlert

    text = " ".join(str(text).split())[:400]
    alert = OperatorAlert.objects.create(kind=kind, text=text, link=link[:200], urgent=urgent)
    emails = operator_emails()
    if emails:
        transaction.on_commit(lambda: _send_operator_email(emails, text, link, urgent))
    return alert


def _send_operator_email(emails, text: str, link: str, urgent: bool) -> None:
    base = (getattr(settings, "ADMIN_SITE_URL", "") or "http://127.0.0.1:8000").rstrip("/")
    subject = f"{'⚠ ' if urgent else ''}Оператору: {text[:80]}{'…' if len(text) > 80 else ''}"
    body = f"{text}\n\n" + (f"Відкрити в адмінці: {base}{link}\n\n" if link else "") + \
        f"Черга «потребує уваги»: {base}/admin/fleet/attentionqueue/\n"
    for email in emails:
        try:
            send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [email])
        except Exception:  # noqa: BLE001 — запис в адмінці вже є
            logger.exception("Не вдалося надіслати лист оператору на %s", email)
