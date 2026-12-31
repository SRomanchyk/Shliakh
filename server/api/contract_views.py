"""Узгодження договору-заявки до підпису (хвиля 5): редакції, пропозиції змін, рішення.

Бізнес-правила — orders/contract_terms.py; тут права, журнал і сповіщення.

Хто пропонує й вирішує: сторона договору (замовник чи перевізник) — керівник, логіст із правом підпису
або адміністратор компанії; компанія з однієї людини може все. Посада без права «суми» (диспетчер)
бачить хід узгодження без сум і нічого не пропонує — умови договору здебільшого гроші.
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from audit.services import log
from companies import roles as perm
from notifications import events as notify
from orders import contract_terms as ct
from orders.models import Allocation, ContractRevision, Offer

from . import access
from .actions import validation_errors

DENIED = ("Змінювати умови договору-заявки може керівник, логіст із правом підпису або адміністратор "
          "компанії, що бачить суми.")


def _side(user, allocation: Allocation) -> str | None:
    ids = access.company_ids(user)
    if allocation.order.customer_id in ids:
        return "customer"
    if allocation.carrier_id in ids:
        return "carrier"
    return None


def can_negotiate(user) -> bool:
    m = access.membership(user)
    return (access.can(user, perm.SIGN) or bool(m and m.is_admin)) and access.sees_money(user)


def _allocation(request, pk) -> tuple[Allocation | None, str | None]:
    allocation = get_object_or_404(
        Allocation.objects.select_related("order__customer", "order__cargo_type", "carrier"), pk=pk)
    side = _side(request.user, allocation)
    if side is None or allocation.own_fleet:
        return None, None
    return allocation, side


def _require(user, allocation: Allocation, side: str) -> None:
    if not can_negotiate(user):
        raise PermissionDenied(DENIED)
    access.require_accreditation(ct.side_company(allocation, side))


def _name(u) -> str:
    return (u.get_full_name() or u.email or u.username) if u else ""


def _mask(terms: dict, money: bool) -> dict:
    return {k: (v if money or not ct.BY_KEY[k].money else None) for k, v in terms.items()}


def _rev_data(rev: ContractRevision, base: dict | None, money: bool, customer_id: int) -> dict:
    diff = ct.diff(base, rev.terms) if base is not None else []
    if not money:
        diff = [{**d, "old": None, "new": None} if d["money"] else d for d in diff]
    return {
        "id": rev.id, "number": rev.number, "status": rev.status, "status_display": rev.get_status_display(),
        "side": None if rev.company_id is None else ("customer" if rev.company_id == customer_id else "carrier"),
        "company": str(rev.company) if rev.company_id else "", "author": _name(rev.author),
        "created_at": rev.created_at, "comment": rev.comment,
        "decided_at": rev.decided_at, "decided_by": _name(rev.decided_by), "decision_comment": rev.decision_comment,
        "terms": _mask(rev.terms, money), "changes": [d for d in diff if d["changed"]],
    }


def negotiation_data(user, allocation: Allocation, side: str) -> dict:
    money = access.sees_money(user)
    revs = list(allocation.revisions.select_related("company", "author", "decided_by").order_by("number"))
    current = ct.current_terms(allocation)
    accepted_before: dict | None = None
    history = []
    for rev in revs:
        # «було» — остання погоджена редакція перед цією (для пропозиції — чинні умови)
        base = current if rev.status == ContractRevision.Status.PROPOSED else accepted_before
        history.append(_rev_data(rev, base, money, allocation.order.customer_id))
        if rev.status == ContractRevision.Status.ACCEPTED:
            accepted_before = rev.terms
    pending = next((h for h in history if h["status"] == ContractRevision.Status.PROPOSED), None)
    last = next((h for h in reversed(history) if h["status"] == ContractRevision.Status.ACCEPTED), None)
    editable = (allocation.contract_status != Allocation.ContractStatus.SIGNED
                and allocation.order.status not in allocation.order.CLOSED)
    return {
        "allocation": allocation.id, "my_side": side, "sees_money": money,
        "can_negotiate": can_negotiate(user) and editable, "editable": editable,
        "contract_status": allocation.contract_status,
        "rate_unit_display": allocation.order.get_rate_unit_display(),
        "current": {"number": last["number"] if last else 1, "at": last["decided_at"] if last else allocation.created_at,
                    "terms": _mask(current, money)},
        "pending": pending,
        "revisions": list(reversed(history)),
        "spec": [{"key": t.key, "label": t.label, "kind": t.kind, "money": t.money, "optional": t.optional}
                 for t in ct.TERMS],
    }


@api_view(["GET"])
def negotiation(request, pk):
    """Стан узгодження: чинні умови, поточна пропозиція, історія редакцій, чи можна пропонувати."""
    allocation, side = _allocation(request, pk)
    if allocation is None:
        return Response({"detail": "Не знайдено."}, status=status.HTTP_404_NOT_FOUND)
    if not allocation.revisions.exists():
        with transaction.atomic():
            ct.ensure_initial(allocation)
    return Response(negotiation_data(request.user, allocation, side))


@api_view(["POST"])
@validation_errors
def propose(request, pk):
    """Запропонувати зміни (нову редакцію). Якщо є пропозиція іншої сторони — це «своя редакція» замість неї."""
    allocation, side = _allocation(request, pk)
    if allocation is None:
        return Response({"detail": "Не знайдено."}, status=status.HTTP_404_NOT_FOUND)
    _require(request.user, allocation, side)
    values = request.data.get("terms") or {}
    if not isinstance(values, dict):
        values = {}
    with transaction.atomic():
        base = ct.current_terms(allocation)
        rev, previous = ct.propose(allocation, side, request.user, values, request.data.get("comment") or "")
        counter = previous is not None and previous.company_id != rev.company_id
        changed = ct.changed_labels(base, rev.terms)
        number = allocation.contract_number or f"до замовлення №{allocation.order.number}"
        replaced = (f" Замість редакції {previous.number}." if previous is not None else "")
        log(request.user, "contract_revision_proposed", allocation,
            f"Договір-заявка {number}: {rev.company} запропонував редакцію {rev.number} "
            f"(змінено: {', '.join(changed).lower()}).{replaced}"
            + (f" Коментар: {rev.comment}" if rev.comment else ""), company=rev.company)
        notify.contract_proposed(rev, changed, request.user, counter=counter)
    allocation.refresh_from_db()
    return Response(negotiation_data(request.user, allocation, side), status=status.HTTP_201_CREATED)


def _decide(request, pk, decision: str):
    rev = get_object_or_404(ContractRevision.objects.select_related("allocation__order__customer",
                                                                    "allocation__carrier", "company"), pk=pk)
    allocation, side = _allocation(request, rev.allocation_id)
    if allocation is None:
        return Response({"detail": "Не знайдено."}, status=status.HTTP_404_NOT_FOUND)
    _require(request.user, allocation, side)
    comment = request.data.get("comment") or ""
    company = ct.side_company(allocation, side)
    number = allocation.contract_number or f"до замовлення №{allocation.order.number}"
    with transaction.atomic():
        if decision == "accepted":
            result = ct.accept(rev, side, request.user, comment)
            rev = result["revision"]
            reset = " Підпис замовника скинуто: договір треба підписати знову." if result["signature_reset"] else ""
            log(request.user, "contract_revision_accepted", allocation,
                f"Договір-заявка {number}: {company} погодив редакцію {rev.number} — це чинні умови.{reset}",
                company=company)
            notify.contract_decided(rev, decision, request.user, signature_reset=result["signature_reset"])
            for offer in Offer.objects.filter(pk__in=result["rejected_offers"]).select_related("carrier", "order"):
                notify.offer_rejected_volume(offer, request.user)
        elif decision == "rejected":
            rev = ct.reject(rev, side, request.user, comment)
            log(request.user, "contract_revision_rejected", allocation,
                f"Договір-заявка {number}: {company} відхилив редакцію {rev.number}. Причина: {rev.decision_comment}",
                company=company)
            notify.contract_decided(rev, decision, request.user)
        else:
            rev = ct.withdraw(rev, side, request.user)
            log(request.user, "contract_revision_withdrawn", allocation,
                f"Договір-заявка {number}: {company} відкликав свою пропозицію (редакція {rev.number}).",
                company=company)
            notify.contract_decided(rev, decision, request.user)
    allocation.refresh_from_db()
    return Response(negotiation_data(request.user, allocation, side))


@api_view(["POST"])
@validation_errors
def accept_revision(request, pk):
    return _decide(request, pk, "accepted")


@api_view(["POST"])
@validation_errors
def reject_revision(request, pk):
    return _decide(request, pk, "rejected")


@api_view(["POST"])
@validation_errors
def withdraw_revision(request, pk):
    return _decide(request, pk, "withdrawn")
