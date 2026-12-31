"""Узгодження договору-заявки до підпису (хвиля 5, рішення 30.12.2026).

Договір-заявка має редакції (ContractRevision). Редакція 1 — з даних угоди (погоджена одразу).
Будь-яка сторона пропонує зміни умов, що впливають на гроші, плюс строк оплати й особливі умови;
друга сторона погоджує, відхиляє з коментарем або пропонує свою редакцію (попередня пропозиція
замінюється). Автор може відкликати свою пропозицію.

- Поки є непогоджена пропозиція — договір не підписують (orders.services.sign_contract).
- Погоджена редакція стає чинними умовами розподілу (Allocation.rate, trips, contract_*): рахунки,
  простої й компенсації рахуються за ними.
- Погодження змін після підпису замовника скидає його підпис (договір знову «Сформовано»).
- Після підпису обома змінювати не можна: далі — запит на зміну рейсу чи додаткова угода.

Права, журнал і сповіщення — у шарі API (api/contract_views.py); тут лише бізнес-правила.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Sum
from django.utils import timezone

from .models import Allocation, ContractRevision, Order


@dataclass(frozen=True)
class Term:
    key: str          # ключ у редакції й API
    label: str        # підпис у формі й порівнянні
    kind: str         # decimal | int | date | text
    field: str        # поле Allocation, куди записується погоджене значення
    money: bool = False      # сума: диспетчер (посада без права «суми») її не бачить
    optional: bool = False   # можна залишити порожнім
    places: int = 2
    min: Decimal | None = None
    max: Decimal | None = None


TERMS = [
    Term("rate", "Ставка, грн", "decimal", "rate", money=True, min=Decimal("1")),
    Term("trips", "Кількість рейсів", "int", "trips", min=Decimal("1")),
    Term("date_from", "Завантаження з", "date", "contract_date_from"),
    Term("date_to", "Завантаження по", "date", "contract_date_to"),
    Term("loading_free_hours", "Безкоштовний час на завантаженні, год", "decimal", "contract_loading_free_hours",
         places=1, min=Decimal("0"), max=Decimal("72")),
    Term("loading_idle_rate", "Простій на завантаженні, грн/год", "decimal", "contract_loading_idle_rate",
         money=True, min=Decimal("0")),
    Term("unloading_free_hours", "Безкоштовний час на вивантаженні, год", "decimal",
         "contract_unloading_free_hours", places=1, min=Decimal("0"), max=Decimal("72")),
    Term("unloading_idle_rate", "Простій на вивантаженні, грн/год", "decimal", "contract_unloading_idle_rate",
         money=True, min=Decimal("0")),
    Term("loss_norm_percent", "Норма природного убутку (недостачі), %", "decimal", "contract_loss_percent",
         places=3, min=Decimal("0"), max=Decimal("5")),
    Term("cargo_price_per_t", "Ціна вантажу за т з ПДВ, грн", "decimal", "contract_cargo_price_per_t",
         optional=True, min=Decimal("1")),
    Term("payment_days", "Строк оплати, днів", "int", "payment_days", optional=True,
         min=Decimal("0"), max=Decimal("365")),
    Term("special_terms", "Особливі умови", "text", "special_terms", optional=True),
]
BY_KEY = {t.key: t for t in TERMS}
# Поля, які перевизначають умову замовлення: збіг із замовленням зберігаємо як «порожньо», щоб спільні зміни
# замовлення (напр. зміна вікна завантаження) і далі доходили до договору.
ORDER_FALLBACK = {
    "date_from": "date_from", "date_to": "date_to",
    "loading_free_hours": "loading_free_hours", "loading_idle_rate": "loading_idle_rate",
    "unloading_free_hours": "unloading_free_hours", "unloading_idle_rate": "unloading_idle_rate",
    "loss_norm_percent": "loss_norm_percent", "cargo_price_per_t": "cargo_price_per_t",
}
SPECIAL_MAX = 3000

R = ContractRevision.Status
S = Allocation.ContractStatus


# --- Значення ---------------------------------------------------------------------------------------

def _to_str(term: Term, value):
    if value is None or value == "":
        return None if term.kind != "text" else ""
    if term.kind == "decimal":
        return f"{Decimal(value).quantize(Decimal(1).scaleb(-term.places))}"
    if term.kind == "int":
        return str(int(value))
    if term.kind == "date":
        return value.isoformat() if isinstance(value, datetime.date) else str(value)
    return str(value)


def _from_str(term: Term, value):
    if value is None or (value == "" and term.kind != "text"):
        return None
    if term.kind == "decimal":
        return Decimal(value)
    if term.kind == "int":
        return int(value)
    if term.kind == "date":
        return datetime.date.fromisoformat(value)
    return value


def current_terms(allocation: Allocation) -> dict:
    """Чинні умови договору (рядками, як у редакції)."""
    return {t.key: _to_str(t, getattr(allocation, t.key)) for t in TERMS}


def parse(allocation: Allocation, values: dict, base: dict) -> dict:
    """Нові умови: base + змінені значення з запиту, перевірені. Повертає словник рядків."""
    errors, result = {}, dict(base)
    for t in TERMS:
        if t.key not in values:
            continue
        raw = values[t.key]
        raw = "" if raw is None else str(raw).strip()
        if raw == "":
            if t.optional:
                result[t.key] = "" if t.kind == "text" else None
            else:
                errors[t.key] = ["Заповніть це поле."]
            continue
        try:
            if t.kind == "decimal":
                v = Decimal(raw.replace(",", ".").replace(" ", ""))
                if not v.is_finite():
                    raise InvalidOperation
            elif t.kind == "int":
                v = Decimal(int(raw))
            elif t.kind == "date":
                result[t.key] = datetime.date.fromisoformat(raw).isoformat()
                continue
            else:
                if len(raw) > SPECIAL_MAX:
                    errors[t.key] = [f"Не довше {SPECIAL_MAX} символів."]
                    continue
                result[t.key] = raw
                continue
        except (InvalidOperation, ValueError):
            errors[t.key] = ["Невірне значення."]
            continue
        if t.min is not None and v < t.min:
            errors[t.key] = [f"Не менше {t.min}."]
        elif t.max is not None and v > t.max:
            errors[t.key] = [f"Не більше {t.max}."]
        else:
            result[t.key] = _to_str(t, v)
    if errors:
        raise ValidationError(errors)
    _check(allocation, result)
    return result


def _check(allocation: Allocation, terms: dict) -> None:
    """Перевірки, що залежать від кількох умов або від замовлення."""
    order = allocation.order
    errors = {}
    if terms["date_from"] and terms["date_to"] and terms["date_to"] < terms["date_from"]:
        errors["date_to"] = ["Дата «по» не може бути раніше дати «з»."]
    trips = int(terms["trips"])
    others = order.allocations.exclude(pk=allocation.pk).aggregate(s=Sum("trips"))["s"] or 0
    if others + trips > order.planned_trips:
        errors["trips"] = [f"Разом вийде {others + trips} рейсів, а в замовленні {order.planned_trips}: "
                           f"цьому перевізнику доступно щонайбільше {order.planned_trips - others}."]
    if order.cargo_type.price_required and not terms["cargo_price_per_t"]:
        errors["cargo_price_per_t"] = [f"Для вантажу «{order.cargo_type}» ціна вантажу обов'язкова: "
                                       "без неї не порахувати компенсацію недостачі."]
    if errors:
        raise ValidationError(errors)


def diff(old: dict, new: dict) -> list[dict]:
    """Порівняння «було → стало» для всіх умов (changed — чи змінилося)."""
    return [{"key": t.key, "label": t.label, "money": t.money, "old": old.get(t.key), "new": new.get(t.key),
             "changed": (old.get(t.key) or None) != (new.get(t.key) or None)} for t in TERMS]


def changed_labels(old: dict, new: dict) -> list[str]:
    return [d["label"] for d in diff(old, new) if d["changed"]]


# --- Редакції ---------------------------------------------------------------------------------------

def ensure_initial(allocation: Allocation) -> ContractRevision:
    """Редакція 1 — з даних угоди (створюється, коли вперше потрібна)."""
    first = allocation.revisions.filter(number=1).first()
    if first is None:
        first = ContractRevision.objects.create(
            allocation=allocation, number=1, status=R.ACCEPTED, created_at=allocation.created_at,
            decided_at=allocation.created_at, comment="З даних угоди", terms=current_terms(allocation),
        )
    return first


def current_revision(allocation: Allocation) -> ContractRevision | None:
    return allocation.revisions.filter(status=R.ACCEPTED).order_by("-number").first()


def pending(allocation: Allocation) -> ContractRevision | None:
    return allocation.revisions.filter(status=R.PROPOSED).first()


def _lock(allocation: Allocation) -> Allocation:
    return Allocation.objects.select_for_update().select_related("order__cargo_type", "carrier",
                                                                 "order__customer").get(pk=allocation.pk)


def _editable(allocation: Allocation) -> None:
    if allocation.own_fleet:
        raise ValidationError("Свій транспорт: договору-заявки немає.")
    if allocation.order.status in Order.CLOSED:
        raise ValidationError(f"Замовлення №{allocation.order.number} "
                              f"{allocation.order.get_status_display().lower()}: умови договору вже не змінюють.")
    if allocation.contract_status == S.SIGNED:
        raise ValidationError("Договір-заявку підписано обома сторонами: умови вже не змінюються. Далі — запит "
                              "на зміну рейсу чи додаткова угода.")


def side_company(allocation: Allocation, side: str):
    return allocation.order.customer if side == "customer" else allocation.carrier


@transaction.atomic
def propose(allocation: Allocation, side: str, user, values: dict, comment: str = "") -> tuple[ContractRevision, ContractRevision | None]:
    """Сторона пропонує нову редакцію. Повертає (нова редакція, замінена попередня пропозиція або None)."""
    allocation = _lock(allocation)
    _editable(allocation)
    ensure_initial(allocation)
    base = current_terms(allocation)
    new = parse(allocation, values, base)
    if not changed_labels(base, new):
        raise ValidationError("Умови не змінилися. Щоб залишити чинну редакцію, відхиліть пропозицію.")
    now = timezone.now()
    previous = pending(allocation)
    if previous is not None:
        previous.status, previous.decided_by, previous.decided_at = R.SUPERSEDED, user, now
        previous.save(update_fields=["status", "decided_by", "decided_at"])
    number = (allocation.revisions.aggregate(m=Max("number"))["m"] or 0) + 1
    rev = ContractRevision.objects.create(
        allocation=allocation, number=number, company=side_company(allocation, side), author=user,
        created_at=now, status=R.PROPOSED, comment=" ".join(str(comment or "").split())[:1000], terms=new,
    )
    return rev, previous


def _own_proposal_guard(rev: ContractRevision, side: str, user_side_should_differ: bool) -> None:
    author_side = "customer" if rev.company_id == rev.allocation.order.customer_id else "carrier"
    if user_side_should_differ and author_side == side:
        raise ValidationError("Свою пропозицію погоджує чи відхиляє інша сторона.")
    if not user_side_should_differ and author_side != side:
        raise ValidationError("Відкликати можна лише свою пропозицію.")


def _locked_rev(rev: ContractRevision) -> ContractRevision:
    rev = ContractRevision.objects.select_for_update().select_related("allocation__order").get(pk=rev.pk)
    if rev.status != R.PROPOSED:
        raise ValidationError(f"Редакція {rev.number} вже має стан «{rev.get_status_display()}».")
    return rev


def _apply(allocation: Allocation, terms: dict) -> list[str]:
    fields = []
    order = allocation.order
    for t in TERMS:
        value = _from_str(t, terms.get(t.key))
        if t.key in ORDER_FALLBACK and value is not None and value == getattr(order, ORDER_FALLBACK[t.key]):
            value = None  # як у замовленні — перевизначення не потрібне
        if t.kind == "text" and value is None:
            value = ""
        setattr(allocation, t.field, value)
        fields.append(t.field)
    return fields


@transaction.atomic
def accept(rev: ContractRevision, side: str, user, comment: str = "") -> dict:
    """Друга сторона погоджує пропозицію: її умови стають чинними. Підпис замовника (якщо був) скидається.
    Повертає {"revision", "signature_reset", "rejected_offers"}."""
    from .services import _sync_status_after_distribution  # статус замовлення за розподілом рейсів

    rev = _locked_rev(rev)
    allocation = _lock(rev.allocation)
    _own_proposal_guard(rev, side, True)
    _editable(allocation)
    _check(allocation, rev.terms)  # обсяг замовлення міг змінитися, поки пропозиція чекала
    old_trips = allocation.trips
    fields = _apply(allocation, rev.terms)
    reset = allocation.contract_status == S.SIGNED_CUSTOMER
    if reset:
        allocation.contract_status = S.DRAFT
        fields.append("contract_status")
    allocation.save(update_fields=fields)
    now = timezone.now()
    rev.status, rev.decided_by, rev.decided_at = R.ACCEPTED, user, now
    rev.decision_comment = " ".join(str(comment or "").split())[:1000]
    rev.save(update_fields=["status", "decided_by", "decided_at", "decision_comment"])
    rejected = []
    if allocation.trips != old_trips:
        order = Order.objects.select_for_update().get(pk=allocation.order_id)
        rejected = _sync_status_after_distribution(order)
    return {"revision": rev, "signature_reset": reset, "rejected_offers": rejected}


@transaction.atomic
def reject(rev: ContractRevision, side: str, user, comment: str) -> ContractRevision:
    comment = " ".join(str(comment or "").split())[:1000]
    if len(comment) < 3:
        raise ValidationError({"comment": ["Напишіть, чому відхиляєте: це побачить інша сторона."]})
    rev = _locked_rev(rev)
    _own_proposal_guard(rev, side, True)
    rev.status, rev.decided_by, rev.decided_at, rev.decision_comment = R.REJECTED, user, timezone.now(), comment
    rev.save(update_fields=["status", "decided_by", "decided_at", "decision_comment"])
    return rev


@transaction.atomic
def withdraw(rev: ContractRevision, side: str, user) -> ContractRevision:
    rev = _locked_rev(rev)
    _own_proposal_guard(rev, side, False)
    rev.status, rev.decided_by, rev.decided_at = R.WITHDRAWN, user, timezone.now()
    rev.save(update_fields=["status", "decided_by", "decided_at"])
    return rev
