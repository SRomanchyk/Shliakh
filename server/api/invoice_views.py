"""Рахунки за рейсом (З-5): на фрахт — перевізник і замовник; на комісію платформи — замовник.

Рахунки виставляються автоматично, коли рейс доставлено (billing/signals.py). Для рейсів,
доставлених раніше, рахунок довиставляється при першому перегляді.
"""

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from billing import invoices
from billing.models import Invoice
from companies import roles as perm
from trips.models import Trip

from . import access


def _trip(user, pk) -> Trip:
    trip = get_object_or_404(
        access.trips(user).select_related("allocation__order__customer", "allocation__carrier"), pk=pk,
    )
    access.require(user, perm.MONEY)  # рахунки — це суми: диспетчер їх не бачить (рішення 28.12.2026)
    return trip


def _visible(user, trip: Trip) -> list[Invoice]:
    kinds = invoices.visible_kinds(trip, access.company_ids(user))
    if not kinds:
        return []
    issued = invoices.issue_invoices(trip)  # нічого не дублює; до доставки — порожньо
    return sorted((i for i in issued if i.kind in kinds), key=lambda i: kinds.index(i.kind))


@api_view(["GET"])
def trip_invoices(request, pk):
    """Рахунки рейсу, які бачить користувач, і чи можна їх уже виставити."""
    trip = _trip(request.user, pk)
    kinds = invoices.visible_kinds(trip, access.company_ids(request.user))
    return Response({
        "available": invoices.can_issue(trip),
        "kinds": kinds,
        "invoices": [invoices.brief(i) for i in _visible(request.user, trip)],
    })


@api_view(["GET"])
def trip_invoice(request, pk, kind):
    """Друкована форма рахунку. Чужий рахунок (не виставник і не платник) — «не знайдено»."""
    trip = _trip(request.user, pk)
    found = next((i for i in _visible(request.user, trip) if i.kind == kind), None)
    if found is None:
        if kind in invoices.visible_kinds(trip, access.company_ids(request.user)) and not invoices.can_issue(trip):
            return Response({"detail": "Рахунок виставляється, коли рейс доставлено й відома вага на вивантаженні."},
                            status=404)
        raise Http404
    # коригування рахунків (хвиля 6): коригування до цього рахунку — посиланнями під рахунком
    from billing.corrections import brief as correction_brief

    return Response({**invoices.document(found),
                     "corrections": [correction_brief(c) for c in found.corrections.order_by("created_at", "id")]})
