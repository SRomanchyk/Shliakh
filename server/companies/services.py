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
from notifications import events as notify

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
    if status == D.REJECTED:
        notify.document_rejected(doc)
    return doc


@transaction.atomic
def set_accreditation(company: Company, level: int, user, reason: str = "") -> Company:
    from accounts.services import require_verified_admin_email  # П-4: спершу підтверджена пошта адміністратора
    require_verified_admin_email(company, level)
    old = company.accreditation
    if old == level:
        return company
    Company.objects.filter(pk=company.pk).update(accreditation=level)
    company.accreditation = level
    text = f"Акредитація: {Company.Accreditation(old).label} → {Company.Accreditation(level).label}"
    log(user, "accreditation", company, f"{text}{f' ({reason})' if reason else ''}", company=company)
    notify.accreditation_changed(company, old, level)
    return company


# --- Блокування компанії оператором (ОП-2) ----------------------------------------------------

def _reason(text: str, what: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ValidationError(f"Вкажіть причину {what}: її побачать працівники компанії й інші оператори.")
    return text[:300]


@transaction.atomic
def block_company(company: Company, reason: str, user) -> Company:
    """Заблокувати компанію: працівники входять і бачать кабінет, але нічого не змінюють і не торгують;
    її відкриті замовлення зникають з ринку. Причину бачать працівники компанії."""
    reason = _reason(reason, "блокування")
    company.blocked_at, company.blocked_by, company.block_reason = timezone.now(), user, reason
    company.save(update_fields=["blocked_at", "blocked_by", "block_reason", "updated_at"])
    log(user, "company_blocked", company, f"Компанію заблоковано оператором. Причина: {reason}", company=company)
    return company


@transaction.atomic
def unblock_company(company: Company, reason: str, user) -> Company:
    reason = _reason(reason, "розблокування")
    was = company.block_reason
    company.blocked_at, company.blocked_by, company.block_reason = None, None, ""
    company.save(update_fields=["blocked_at", "blocked_by", "block_reason", "updated_at"])
    log(user, "company_unblocked", company,
        f"Компанію розблоковано. Причина: {reason}{f' (було заблоковано: {was})' if was else ''}", company=company)
    return company


def upload_document(company: Company, user, kind: str, file, number: str = "", valid_to=None) -> CompanyDocument:
    doc = CompanyDocument(company=company, kind=kind, file=file, number=number, valid_to=valid_to, uploaded_by=user)
    doc.full_clean()
    doc.save()
    log(user, "document_uploaded", doc, f"Завантажено на перевірку: {doc.get_kind_display()}", company=company)
    from notifications.events import operator_alert  # черга оператора (розрив 11)
    operator_alert("company_doc", f"Документ на перевірку: {doc.get_kind_display()} — {company}.", doc)
    return doc


# --- Колеги компанії (С-2) -------------------------------------------------------------------

def _email_taken(email: str, company: Company) -> str | None:
    """Чому цю пошту не можна запросити в компанію; None — можна.

    Людину без компанії (напр. звільнену з попередньої) запросити можна: вона приймає запрошення
    своїм наявним паролем. Обліковий запис оператора платформи чи заблокований — лише через оператора.
    """
    user = get_user_model().objects.filter(email__iexact=email).first()
    if user is None:
        return None
    m = Membership.objects.filter(user=user).select_related("company").first()
    if m and m.company_id == company.id:
        return "Ця людина вже працює у вашій компанії."
    if m:
        return ("Людина з цією поштою вже працює в іншій компанії на платформі. Одна людина — одна компанія: "
                "запросіть її на іншу пошту або попросіть ту компанію спершу звільнити її.")
    if user.is_staff or not user.is_active:
        return "Обліковий запис із цією поштою вже є на платформі. Зверніться до оператора платформи."
    return None


def existing_account(email: str):
    """Наявний обліковий запис без компанії, який приймає запрошення своїм паролем; інакше None."""
    user = get_user_model().objects.filter(email__iexact=email).first()
    if user is None or user.memberships.exists():
        return None
    return user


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
    """Людина приймає запрошення: членство в компанії.

    Нова людина задає ім'я, прізвище й пароль — створюємо обліковий запис. Людина, що вже має
    обліковий запис без компанії (напр. звільнена з попередньої), підтверджує його своїм паролем:
    посилання не дає змінити пароль чужого облікового запису.
    """
    inv = Invitation.objects.select_for_update().select_related("company").get(pk=inv.pk)
    if inv.status != "pending":
        raise ValidationError("Запрошення вже недійсне. Попросіть адміністратора компанії надіслати нове.")
    reason = _email_taken(inv.email, inv.company)
    if reason:
        raise ValidationError(reason)
    user = existing_account(inv.email)
    if user is not None:
        if not user.check_password(password or ""):
            raise ValidationError({"password": ["Невірний пароль від вашого облікового запису."]})
        joined = "Запрошення прийнято наявним обліковим записом"
    else:
        first_name, last_name = (first_name or "").strip()[:150], (last_name or "").strip()[:150]
        errors = {}
        if not first_name:
            errors["first_name"] = ["Вкажіть ім'я."]
        if not last_name:
            errors["last_name"] = ["Вкажіть прізвище."]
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
        joined = "Запрошення прийнято"
    Membership.objects.create(user=user, company=inv.company, position=inv.position)
    inv.accepted_at = timezone.now()
    inv.save(update_fields=["accepted_at"])
    log(user, "invitation_accepted", inv, f"{joined}, доступ надано: {user} ({inv.email})", company=inv.company)
    return user


def _keep_an_admin(member: Membership, text: str) -> None:
    """У компанії завжди лишається хоча б один активний адміністратор, крім member."""
    others = (Membership.objects.select_for_update()
              .filter(company_id=member.company_id, is_admin=True, is_active=True).exclude(pk=member.pk))
    if member.is_admin and member.is_active and not others.exists():
        raise ValidationError(text)


@transaction.atomic
def set_member_active(member: Membership, active: bool, user) -> Membership:
    """Адміністратор вимикає або вмикає доступ колеги. Себе вимкнути не можна."""
    if member.user_id == user.id:
        raise ValidationError("Власний доступ вимкнути не можна.")
    if member.is_active == active:
        return member
    if not active:
        _keep_an_admin(member, "Це останній адміністратор компанії: спершу призначте іншого.")
    member.is_active = active
    member.save(update_fields=["is_active"])
    text = "Увімкнено" if active else "Вимкнено"
    log(user, "member_enabled" if active else "member_disabled", member,
        f"{text} доступ: {member.user} ({member.user.email})", company=member.company)
    return member


@transaction.atomic
def change_member(member: Membership, user, position: str | None = None, is_admin: bool | None = None,
                  can_sign: bool | None = None) -> Membership:
    """Адміністратор змінює посаду колеги (від неї залежать права — companies/roles.py), робить його
    адміністратором компанії або знімає ці права — у тому числі з себе, якщо в компанії лишається
    інший активний адміністратор, — і ставить чи знімає позначку «має право підпису»."""
    who = f"{member.user} ({member.user.email})"
    if position is not None and position != member.position:
        if position not in Membership.Position.values:
            raise ValidationError({"position": "Оберіть посаду."})
        old = member.get_position_display()
        member.position = position
        member.save(update_fields=["position"])
        log(user, "member_role_changed", member,
            f"Посада {who}: {old.lower()} → {member.get_position_display().lower()}", company=member.company)
    if is_admin is not None and is_admin != member.is_admin:
        if not is_admin:
            _keep_an_admin(member, "У компанії має лишатися хоча б один активний адміністратор: "
                                   "спершу призначте іншого.")
        member.is_admin = is_admin
        member.save(update_fields=["is_admin"])
        if is_admin:
            log(user, "member_admin_granted", member, f"Призначено адміністратором компанії: {who}",
                company=member.company)
        else:
            log(user, "member_admin_revoked", member, f"Знято права адміністратора компанії: {who}",
                company=member.company)
    if can_sign is not None and can_sign != member.can_sign:
        member.can_sign = can_sign
        member.save(update_fields=["can_sign"])
        log(user, "member_sign_granted" if can_sign else "member_sign_revoked", member,
            f"{'Надано' if can_sign else 'Знято'} право підпису договорів-заявок: {who}", company=member.company)
    return member


@transaction.atomic
def dismiss_member(member: Membership, user) -> None:
    """Звільнити колегу: членство видаляємо, обліковий запис лишається. Без компанії людина
    не входить у кабінет, але її можна запросити в іншу компанію. Себе звільнити не можна."""
    if member.user_id == user.id:
        raise ValidationError("Себе звільнити не можна. Попросіть іншого адміністратора компанії.")
    _keep_an_admin(member, "Це останній адміністратор компанії: спершу призначте іншого.")
    who = f"{member.user} ({member.user.email}), {member.get_position_display().lower()}"
    log(user, "member_dismissed", member, f"Звільнено з компанії: {who}", company=member.company)
    member.delete()
