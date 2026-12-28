"""Рішення оператора щодо акредитації (ОП-1) і колеги компанії (С-2). Усе пишеться в журнал (ОП-5)."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from audit.services import log

from .models import Company, CompanyDocument, Invitation, Membership

D = CompanyDocument.Status


@transaction.atomic
def review_document(doc: CompanyDocument, status: str, user, note: str = "") -> CompanyDocument:
    if status not in (D.APPROVED, D.REJECTED):
        raise ValidationError("Рішення — «перевірено» або «відхилено».")
    note = (note or "").strip()
    if status == D.REJECTED and not note:
        raise ValidationError("Напишіть, чому документ відхилено: компанія побачить цей коментар.")
    doc.status, doc.review_note = status, note
    doc.reviewed_by, doc.reviewed_at = user, timezone.now()
    doc.save(update_fields=["status", "review_note", "reviewed_by", "reviewed_at"])
    verdict = "перевірено" if status == D.APPROVED else f"відхилено: {note}"
    log(user, f"document_{status}", doc, f"{doc.get_kind_display()} — {verdict}", company=doc.company)
    return doc


@transaction.atomic
def set_accreditation(company: Company, level: int, user, reason: str = "") -> Company:
    old = company.accreditation
    if old == level:
        return company
    Company.objects.filter(pk=company.pk).update(accreditation=level)
    company.accreditation = level
    text = f"Акредитація: {Company.Accreditation(old).label} → {Company.Accreditation(level).label}"
    log(user, "accreditation", company, f"{text}{f' ({reason})' if reason else ''}", company=company)
    return company


def upload_document(company: Company, user, kind: str, file, number: str = "", valid_to=None) -> CompanyDocument:
    doc = CompanyDocument(company=company, kind=kind, file=file, number=number, valid_to=valid_to, uploaded_by=user)
    doc.full_clean()
    doc.save()
    log(user, "document_uploaded", doc, f"Завантажено на перевірку: {doc.get_kind_display()}", company=company)
    return doc


# --- Колеги компанії (С-2) -------------------------------------------------------------------

def _email_taken(email: str, company: Company) -> str | None:
    """Чому цю пошту не можна запросити в компанію; None — можна."""
    user = get_user_model().objects.filter(email__iexact=email).first()
    if user is None:
        return None
    m = Membership.objects.filter(user=user).select_related("company").first()
    if m and m.company_id == company.id:
        return "Ця людина вже працює у вашій компанії."
    if m:
        return ("Людина з цією поштою вже працює в іншій компанії на платформі. Одна людина — одна компанія: "
                "запросіть її на іншу пошту або попросіть ту компанію спершу вимкнути їй доступ і звернутися до оператора.")
    return "Обліковий запис із цією поштою вже є на платформі. Зверніться до оператора платформи."


@transaction.atomic
def invite_colleague(company: Company, user, email: str, position: str) -> tuple[Invitation, str]:
    email = (email or "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        raise ValidationError({"email": "Вкажіть правильну пошту, напр. name@company.ua."})
    if position not in Membership.Position.values:
        raise ValidationError({"position": "Оберіть посаду."})
    reason = _email_taken(email, company)
    if reason:
        raise ValidationError({"email": reason})
    inv, token = Invitation.issue(company, email, position, user)
    log(user, "invitation_sent", inv, f"Запрошено колегу {email} ({inv.get_position_display().lower()})", company=company)
    return inv, token


def send_invitation_email(inv: Invitation, link: str) -> bool:
    """Лист із посиланням. Без налаштованої пошти Django пише лист у консоль сервера."""
    who = str(inv.invited_by) if inv.invited_by else "Адміністратор"
    body = (
        f"Добрий день!\n\n{who} запрошує вас працювати в кабінеті компанії {inv.company} на платформі «Шлях» "
        f"(посада: {inv.get_position_display().lower()}).\n\n"
        f"Щоб прийняти запрошення й задати пароль, відкрийте посилання:\n{link}\n\n"
        f"Посилання діє до {timezone.localtime(inv.expires_at):%d.%m.%Y %H:%M}. "
        "Якщо ви не чекали цього листа, просто проігноруйте його."
    )
    try:
        send_mail(f"Запрошення в кабінет {inv.company} — «Шлях»", body, settings.DEFAULT_FROM_EMAIL, [inv.email])
        return True
    except Exception:  # noqa: BLE001 — лист не дійшов, але посилання адміністратор може надіслати сам
        return False


@transaction.atomic
def revoke_invitation(inv: Invitation, user) -> Invitation:
    if inv.status != "pending":
        raise ValidationError("Відкликати можна лише запрошення, яке ще чекає.")
    inv.revoked_at = timezone.now()
    inv.save(update_fields=["revoked_at"])
    log(user, "invitation_revoked", inv, f"Відкликано запрошення {inv.email}", company=inv.company)
    return inv


@transaction.atomic
def accept_invitation(inv: Invitation, first_name: str, last_name: str, password: str):
    """Нова людина приймає запрошення: обліковий запис + членство в компанії."""
    inv = Invitation.objects.select_for_update().select_related("company").get(pk=inv.pk)
    if inv.status != "pending":
        raise ValidationError("Запрошення вже недійсне. Попросіть адміністратора компанії надіслати нове.")
    first_name, last_name = (first_name or "").strip()[:150], (last_name or "").strip()[:150]
    errors = {}
    if not first_name:
        errors["first_name"] = ["Вкажіть ім'я."]
    if not last_name:
        errors["last_name"] = ["Вкажіть прізвище."]
    reason = _email_taken(inv.email, inv.company)
    if reason:
        raise ValidationError(reason)
    User = get_user_model()
    user = User(email=inv.email, first_name=first_name, last_name=last_name)
    try:
        validate_password(password or "", user)
    except ValidationError as e:
        errors["password"] = e.messages
    if errors:
        raise ValidationError(errors)
    user.set_password(password)
    user.save()
    Membership.objects.create(user=user, company=inv.company, position=inv.position)
    inv.accepted_at = timezone.now()
    inv.save(update_fields=["accepted_at"])
    log(user, "invitation_accepted", inv, f"Запрошення прийнято, доступ надано: {user} ({inv.email})", company=inv.company)
    return user


@transaction.atomic
def set_member_active(member: Membership, active: bool, user) -> Membership:
    """Адміністратор вимикає або вмикає доступ колеги. Себе вимкнути не можна."""
    if member.user_id == user.id:
        raise ValidationError("Власний доступ вимкнути не можна.")
    if member.is_active == active:
        return member
    member.is_active = active
    member.save(update_fields=["is_active"])
    text = "Увімкнено" if active else "Вимкнено"
    log(user, "member_enabled" if active else "member_disabled", member,
        f"{text} доступ: {member.user} ({member.user.email})", company=member.company)
    return member
