"""Рішення оператора щодо акредитації (ОП-1). Кожне рішення пишеться в журнал (ОП-5)."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import log

from .models import Company, CompanyDocument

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
