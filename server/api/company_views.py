"""Документи компанії для акредитації (С-1 у кабінеті; перевіряє оператор в ОП-1)."""

import datetime
import os

from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from companies import roles as perm, services
from companies.models import CompanyDocument

from . import access
from .media_views import serve_file


def _doc(d: CompanyDocument) -> dict:
    return {
        "id": d.id,
        "kind": d.kind,
        "kind_display": d.get_kind_display(),
        "number": d.number,
        "valid_to": d.valid_to,
        "expired": bool(d.valid_to and d.valid_to < datetime.date.today()),
        "status": d.status,
        "status_display": d.get_status_display(),
        "review_note": d.review_note,
        "uploaded_at": d.uploaded_at,
        "reviewed_at": d.reviewed_at,
        "file_name": os.path.basename(d.file.name),
    }


@api_view(["GET", "POST"])
@parser_classes([JSONParser, MultiPartParser])
def documents(request, pk):
    company = get_object_or_404(access.companies(request.user), pk=pk)
    if request.method == "POST":
        access.require(request.user, perm.DOCUMENTS)
        valid_to = request.data.get("valid_to") or None
        try:
            if valid_to:
                valid_to = datetime.date.fromisoformat(valid_to)
            file = request.FILES.get("file")
            if not file:
                raise DjangoValidationError({"file": "Додайте скан-копію документа."})
            doc = services.upload_document(
                company, request.user, request.data.get("kind", ""), file,
                number=(request.data.get("number") or "").strip()[:60], valid_to=valid_to,
            )
        except ValueError as e:
            raise ValidationError({"detail": "Дата «діє до» має бути у форматі РРРР-ММ-ДД."}) from e
        except DjangoValidationError as e:
            errors = e.message_dict if hasattr(e, "error_dict") else {"detail": e.messages}
            first = next(iter(errors.values()))[0]
            raise ValidationError({"detail": first, "errors": errors}) from e
        return Response(_doc(doc), status=status.HTTP_201_CREATED)
    return Response({
        "kinds": [{"value": v, "label": label} for v, label in CompanyDocument.Kind.choices],
        "documents": [_doc(d) for d in company.documents.order_by("-uploaded_at")],
    })


@api_view(["GET"])
def document_file(request, pk):
    doc = get_object_or_404(CompanyDocument.objects.filter(company_id__in=access.company_ids(request.user)), pk=pk)
    return serve_file(doc.file)
