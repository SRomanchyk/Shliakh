"""Дії з точками, спільні для кабінету й адмінки оператора (Д-1)."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import log
from notifications.models import Notification
from notifications.services import notify

from .models import Point, PointClaim, PointCorrection, PointLink


def verify(point: Point, user, note: str = "") -> Point:
    """Оператор перевірив адресу за документом, мітку на карті й контакт."""
    point.verification = Point.Verification.VERIFIED
    point.verified_at, point.verified_by = timezone.now(), user
    if note:
        point.verification_note = note[:300]
    point.save(update_fields=["verification", "verified_at", "verified_by", "verification_note", "updated_at"])
    log(user, "point_verified", point, f"Точку «{point}» перевірено", company=point.company)
    if point.company_id:
        notify(point.company, Notification.Kind.ACCREDITATION, f"Точку «{point}» перевірено оператором.",
               "/cabinet/points")
    return point


def unverify(point: Point, user=None, reason: str = "") -> None:
    """Адресу чи мітку змінено — потрібна нова перевірка."""
    if point.verification == Point.Verification.UNVERIFIED:
        return
    point.verification = Point.Verification.UNVERIFIED
    point.verified_at = point.verified_by = None
    if reason:
        point.verification_note = reason[:300]


@transaction.atomic
def approve_claim(claim: PointClaim, user, note: str = "") -> PointClaim:
    if claim.status != PointClaim.Status.PENDING:
        raise ValidationError("Заявку вже розглянуто.")
    point = claim.point
    previous = point.company
    point.company = claim.company
    if claim.title_doc_scan and not point.title_doc_scan:
        point.title_doc_scan, point.title_doc_kind = claim.title_doc_scan, claim.title_doc_kind
    point.save()
    PointLink.objects.update_or_create(point=point, company=claim.company,
                                       defaults={"source": PointLink.Source.OWNER})
    claim.status, claim.decided_by, claim.decided_at = PointClaim.Status.APPROVED, user, timezone.now()
    claim.decision_note = note[:300]
    claim.save()
    # Інші заявки на ту саму точку — відхилити: власник один
    for other in point.claims.filter(status=PointClaim.Status.PENDING).exclude(pk=claim.pk):
        reject_claim(other, user, f"Власником підтверджено іншу компанію: {claim.company}.")
    log(user, "point_claim_approved", point, f"Власник точки «{point}»: {claim.company}"
        + (f" (був {previous})" if previous and previous != claim.company else ""), company=claim.company)
    notify(claim.company, Notification.Kind.ACCREDITATION,
           f"Оператор підтвердив: «{point}» — ваш склад. Тепер точку змінюєте ви.", "/cabinet/points")
    if previous and previous != claim.company:
        notify(previous, Notification.Kind.ACCREDITATION,
               f"Власником точки «{point}» оператор записав іншу компанію: {claim.company}.", "/cabinet/points")
    return claim


def reject_claim(claim: PointClaim, user, note: str = "") -> PointClaim:
    if claim.status != PointClaim.Status.PENDING:
        raise ValidationError("Заявку вже розглянуто.")
    claim.status, claim.decided_by, claim.decided_at = PointClaim.Status.REJECTED, user, timezone.now()
    claim.decision_note = note[:300]
    claim.save()
    notify(claim.company, Notification.Kind.ACCREDITATION,
           f"Заявку «Це мій склад» для «{claim.point}» відхилено." + (f" {note}" if note else ""),
           "/cabinet/points")
    return claim


def resolve_correction(correction: PointCorrection, user, status: str, reply: str = "") -> PointCorrection:
    if status not in (PointCorrection.Status.ACCEPTED, PointCorrection.Status.REJECTED):
        raise ValidationError({"status": "Оберіть «враховано» або «відхилено»."})
    if correction.status != PointCorrection.Status.OPEN:
        raise ValidationError("Пропозицію вже розглянуто.")
    correction.status, correction.reply = status, reply[:500]
    correction.resolved_by, correction.resolved_at = user, timezone.now()
    correction.save()
    return correction
