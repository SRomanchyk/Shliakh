"""Посилання на замовлення для знайомих перевізників (рішення 30.12.2026): видати, відкликати, погодитися.

Тут бізнес-правила; хто діє (замовник свого замовлення, перевізник із правом рішення) — у шарі API
(`api/order_share_views.py`). Погодження за особистим посиланням іде тим самим шляхом, що й прийняття
пропозиції замовником (`orders.services.accept_offer`): пропозиція → розподіл → договір-заявка на підпис.
"""

import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from companies.models import Company
from fleet.models import Trailer
from orders import services as order_services
from orders.models import Allocation, Offer, Order

from .models import OrderShareLink

L = OrderShareLink

NOT_PUBLISHED = "Посилання можна видати лише на опубліковане замовлення, яке чекає пропозицій."


def _require_published(order: Order) -> None:
    if order.status != Order.Status.PUBLISHED:
        raise ValidationError(NOT_PUBLISHED)


# --- Замовник: видати й відкликати ----------------------------------------------------------------

def open_link(order: Order):
    """Діюче звичайне посилання замовлення або None."""
    return order.share_links.filter(kind=L.Kind.OPEN, revoked_at__isnull=True).first()


@transaction.atomic
def issue_open(order: Order, user, reissue: bool = False) -> tuple[OrderShareLink, bool]:
    """Звичайне посилання: наявне або нове. reissue — старе перестає діяти, видаємо нове.
    Повертає (посилання, чи створено нове)."""
    Order.objects.select_for_update().filter(pk=order.pk).first()  # два натиски поспіль — одне посилання
    current = open_link(order)
    if current is not None and not reissue:
        return current, False
    _require_published(order)
    if current is not None:
        current.revoked_at, current.revoked_by = timezone.now(), user
        current.save(update_fields=["revoked_at", "revoked_by"])
    link, _token = L.issue_open(order, user)
    return link, True


def _parse_rate(value) -> Decimal:
    try:
        rate = Decimal(str(value).strip().replace(",", ".").replace(" ", ""))
    except (InvalidOperation, TypeError):
        raise ValidationError({"rate": ["Вкажіть ставку числом, напр. 1750."]})
    if not rate.is_finite() or rate < 1 or rate >= Decimal("100000000"):
        raise ValidationError({"rate": ["Ставка має бути від 1 грн."]})
    return rate.quantize(Decimal("0.01"))


def _parse_int(value, field: str, label: str) -> int:
    text = str(value if value is not None else "").strip()
    if not text.isdigit():
        raise ValidationError({field: [f"Вкажіть {label} цілим числом."]})
    return int(text)


def clean_company_code(value) -> str:
    code = re.sub(r"\s", "", str(value or ""))
    if code and not re.fullmatch(r"\d{8}|\d{10}", code):
        raise ValidationError({"company_code": ["Код ЄДРПОУ — 8 цифр, РНОКПП ФОП — 10 цифр."]})
    return code


@transaction.atomic
def issue_personal(order: Order, user, rate, trips, company_code="", days=None) -> tuple[OrderShareLink, str]:
    """Особисте посилання з готовою ставкою. Повертає запис і секрет (показується один раз)."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    _require_published(order)
    rate = _parse_rate(rate)
    trips = _parse_int(trips, "trips", "кількість рейсів")
    free = order.free_trips
    if trips < 1 or trips > free:
        raise ValidationError({"trips": [f"Кількість рейсів — від 1 до {free} (стільки вільних у замовленні)."]})
    code = clean_company_code(company_code)
    if code and code == order.customer.code:
        raise ValidationError({"company_code": ["Це код вашої компанії: особисте посилання — для перевізника."]})
    days = L.DEFAULT_DAYS if days in (None, "") else _parse_int(days, "days", "строк у днях")
    if not 1 <= days <= L.MAX_DAYS:
        raise ValidationError({"days": [f"Строк дії — від 1 до {L.MAX_DAYS} днів."]})
    return L.issue_personal(order, rate, trips, code, days, user)


@transaction.atomic
def revoke(link: OrderShareLink, user) -> OrderShareLink:
    link = L.objects.select_for_update().get(pk=link.pk)
    if link.status == "accepted":
        raise ValidationError("За цим посиланням уже погодилися: відкликати його не можна.")
    if link.revoked_at is None:
        link.revoked_at, link.revoked_by = timezone.now(), user
        link.save(update_fields=["revoked_at", "revoked_by"])
    return link


# --- Перевізник: чи можна погодитися (особисте) і погодження -----------------------------------------

def link_closed_reason(link: OrderShareLink) -> str | None:
    """Чому посилання більше не діє для всіх (None — діє)."""
    status = link.status
    if status == "revoked":
        return "Замовник відкликав це посилання. Попросіть у нього нове."
    if status == "expired":
        return "Строк дії посилання минув. Попросіть у замовника нове."
    if status == "accepted":
        return "За цим посиланням уже погодився перевізник: воно одноразове."
    if link.order.status != Order.Status.PUBLISHED:
        return f"Замовлення №{link.order.number} вже не приймає пропозицій ({link.order.get_status_display().lower()})."
    return None


def accept_blocker(link: OrderShareLink, carrier: Company | None) -> str | None:
    """Чому компанія не може погодитися за особистим посиланням (None — може). Права за посадою, блокування
    й акредитацію перевіряє шар API; тут — умови самого замовлення."""
    if carrier is None:
        return "Погодитися може лише компанія-перевізник."
    reason = link_closed_reason(link)
    if reason:
        return reason
    order = link.order
    if order.customer_id == carrier.pk:
        return "Це ваше власне замовлення."
    if order.customer.blocked_at is not None:
        return "Замовника заблоковано оператором платформи: погодитися зараз не можна."
    if link.company_code and link.company_code != carrier.code:
        return "Це посилання замовник видав іншій компанії. Попросіть у нього посилання для вашої."
    if Allocation.objects.filter(order=order, carrier=carrier).exists():
        return ("У вашої компанії вже є договір-заявка на це замовлення. Щоб змінити кількість рейсів, "
                "домовтеся із замовником.")
    if not Trailer.objects.filter(carrier=carrier, body=order.body, is_active=True).exists():
        return (f"У вашому автопарку немає власного причепа типу «{order.get_body_display()}»: "
                "субпідрядники заборонені. Додайте причіп у розділі «Автопарк».")
    free = order.free_trips
    if link.trips > free:
        return (f"У посиланні {link.trips} рейс(ів), а вільних у замовленні лишилося {free}. "
                "Попросіть у замовника нове посилання.")
    return None


@transaction.atomic
def accept(link: OrderShareLink, carrier: Company, user) -> tuple[OrderShareLink, Allocation, Offer, list[int]]:
    """«Погоджуюсь»: прийнята пропозиція на рейси з посилання й договір-заявка на підпис (як після
    accept_offer). Повертає посилання, розподіл, пропозицію й id пропозицій інших перевізників, які
    відхилено, бо обсяг розподілено."""
    link = L.objects.select_for_update().select_related("order__customer").get(pk=link.pk)
    order = Order.objects.select_for_update().get(pk=link.order_id)
    link.order = order
    if link.kind != L.Kind.PERSONAL:
        raise ValidationError("За звичайним посиланням подайте свою пропозицію: ставку й кількість рейсів.")
    reason = accept_blocker(link, carrier)
    if reason:
        raise ValidationError(reason)
    # Своя нова пропозиція цього перевізника замінюється погодженням за посиланням
    Offer.objects.filter(order=order, carrier=carrier, status=Offer.Status.PENDING).update(
        status=Offer.Status.WITHDRAWN)
    others = list(order.offers.filter(status=Offer.Status.PENDING).values_list("pk", flat=True))
    offer = Offer(order=order, carrier=carrier, rate=link.rate, trips=link.trips,
                  comment="Погоджено за особистим посиланням замовника")
    offer.full_clean()
    offer.save()
    allocation = order_services.accept_offer(offer)
    link.accepted_at, link.accepted_by, link.accepted_company, link.allocation = (
        timezone.now(), user, carrier, allocation)
    link.save(update_fields=["accepted_at", "accepted_by", "accepted_company", "allocation"])
    rejected = list(Offer.objects.filter(pk__in=others, status=Offer.Status.REJECTED).values_list("pk", flat=True))
    return link, allocation, offer, rejected
