"""ТТН (рішення 30.12.2026, хвиля 5): серія номерів ТТН вантажовідправника.

Номер ТТН — «<префікс>-<рік>-<6 цифр>» у серії відправника (trips.models.next_ttn_number). Префікс і початковий
номер змінює лише адміністратор компанії (як реквізити); бачать усі працівники компанії.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from audit.services import log
from companies import roles as perm
from trips.models import TtnCounter

from . import access
from .actions import validation_errors


def series_data(user, company) -> dict:
    year = timezone.localdate().year
    counter = TtnCounter.objects.filter(company=company, year=year).first()
    last = counter.last if counter else 0
    prefix = company.ttn_prefix or company.suggest_ttn_prefix()
    nxt = max(last + 1, company.ttn_start_number)
    return {
        "company": company.id,
        "is_shipper": company.is_shipper,
        "prefix": company.ttn_prefix,
        "suggested_prefix": prefix,
        "start_number": company.ttn_start_number,
        "year": year,
        "last_issued": last,
        "next_number": f"{prefix}-{year}-{nxt:06d}",
        "can_edit": access.can(user, perm.REQUISITES) and company.blocked_at is None,
    }


@api_view(["GET", "POST"])
@validation_errors
def ttn_series(request, pk):
    """GET — налаштування серії ТТН своєї компанії; POST {prefix, start_number} — зміна (адміністратор)."""
    company = get_object_or_404(access.companies(request.user), pk=pk)
    if request.method == "GET":
        return Response(series_data(request.user, company))
    access.require(request.user, perm.REQUISITES)
    access.require_not_blocked(company)
    data = request.data
    old = (company.ttn_prefix, company.ttn_start_number)
    if "prefix" in data:
        company.ttn_prefix = str(data.get("prefix") or "").strip().upper()
    if "start_number" in data:
        raw = str(data.get("start_number") or "").strip()
        if not raw.isdigit() or int(raw) < 1:
            raise ValidationError({"start_number": ["Початковий номер — ціле число від 1."]})
        company.ttn_start_number = int(raw)
    company.full_clean()
    with transaction.atomic():
        company.save(update_fields=["ttn_prefix", "ttn_start_number", "updated_at"])
        if (company.ttn_prefix, company.ttn_start_number) != old:
            log(request.user, "company_changed", company,
                f"Серія ТТН: префікс «{company.ttn_prefix or 'з назви'}», початковий номер {company.ttn_start_number}.",
                company=company)
    return Response(series_data(request.user, company))

