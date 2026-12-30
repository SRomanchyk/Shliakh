"""Відгуки перевізників про замовників і рейтинг замовника (рішення 29.12.2026, хвиля 2).

Дзеркало api/review_views.py. Після доставки рейсу перевізник (керівник або логіст) ставить замовнику
загальну оцінку 1–5, за бажанням — оцінки за критеріями (своєчасність оплати, простої на точках,
чесність ваги) і короткий коментар: один відгук на рейс, змінити можна протягом 7 днів.
Відгук рейсу бачать перевізник і замовник цього рейсу. Список відгуків про замовника бачать сам замовник
і всі акредитовані перевізники платформи (за аналогією з рішенням 28.12.2026 про відгуки замовників).
Назву перевізника-автора бачить лише сам замовник: іншим не розкриваємо, хто з ким працює.

Замовник може один раз відповісти на кожен відгук про себе; відповідь бачать усі, хто бачить відгук.
"""

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from audit.services import log
from companies.models import Company
from notifications import events as notify
from trips.models import CustomerReview, Trip, customer_rating

from . import access

COMMENT_MAX = 500

NOT_ACCREDITED = ("Відгуки про замовників бачать акредитовані перевізники. "
                  "Після перевірки вашої компанії оператором вони з’являться тут.")


def review_data(review: CustomerReview, show_carrier: bool) -> dict:
    trip = review.trip
    data = {
        "id": review.id,
        "rating": review.rating,
        "criteria": {k: getattr(review, k) for k, _ in CustomerReview.CRITERIA},
        "comment": review.comment,
        "created_at": review.created_at,
        "updated_at": review.updated_at,
        "editable_until": review.editable_until,
        "cargo_name": trip.allocation.order.cargo_name,
        "reply": {"text": review.reply, "created_at": review.replied_at} if review.replied_at else None,
    }
    if show_carrier:
        data |= {"carrier": str(review.carrier), "ttn_number": trip.ttn_number, "trip_id": trip.id}
    return data


def criteria_labels() -> list[dict]:
    return [{"key": k, "label": label} for k, label in CustomerReview.CRITERIA]


def _trip_state(user, trip: Trip) -> dict:
    ids = access.company_ids(user)
    order = trip.allocation.order
    is_carrier = trip.allocation.carrier_id in ids
    is_customer = order.customer_id in ids
    review = (CustomerReview.objects.filter(trip=trip)
              .select_related("carrier", "trip__allocation__order").first())
    delivered = trip.status == Trip.Status.DELIVERED
    return {
        "review": review_data(review, show_carrier=True) if review else None,
        "criteria": criteria_labels(),
        # власний транспорт: відгук сам про себе не пишуть
        "can_write": is_carrier and delivered and review is None and access.can(user, "review")
        and not trip.own_fleet,
        "can_edit": is_carrier and review is not None and review.can_edit() and access.can(user, "review"),
        "is_carrier": is_carrier,
        "can_reply": is_customer and review is not None and review.replied_at is None,
        "rating": customer_rating(order.customer_id),
        "customer": {"id": order.customer_id, "title": str(order.customer)},
    }


def _visible_trip(user, pk) -> Trip:
    """Відгук рейсу бачать лише перевізник і замовник цього рейсу; іншим — «не знайдено»."""
    ids = access.company_ids(user)
    return get_object_or_404(
        Trip.objects.select_related("allocation__order__customer", "allocation__carrier").filter(
            Q(allocation__order__customer_id__in=ids) | Q(allocation__carrier_id__in=ids)
        ),
        pk=pk,
    )


def _score(data, key, required: bool) -> int | None:
    raw = data.get(key)
    if raw in (None, "") and not required:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if not 1 <= value <= 5:
        raise ValidationError({key: "Оцінка — від 1 до 5."})
    return value


def _clean(data) -> dict:
    out = {"rating": _score(data, "rating", required=True)}
    criteria = data.get("criteria") if isinstance(data.get("criteria"), dict) else data
    for k, _ in CustomerReview.CRITERIA:
        out[k] = _score(criteria, k, required=False)
    comment = str(data.get("comment") or "").strip()
    if len(comment) > COMMENT_MAX:
        raise ValidationError({"comment": f"Коментар — до {COMMENT_MAX} символів."})
    out["comment"] = comment
    return out


@api_view(["GET", "POST"])
def trip_customer_review(request, pk):
    """GET — стан відгуку рейсу; POST {rating, criteria: {payment, idle, weight}, comment} — залишити чи змінити."""
    trip = _visible_trip(request.user, pk)
    if request.method == "GET":
        return Response(_trip_state(request.user, trip))

    access.require_writable(request.user)
    if trip.allocation.carrier_id not in access.company_ids(request.user):
        raise PermissionDenied("Відгук про замовника залишає перевізник рейсу.")
    if trip.own_fleet:
        raise ValidationError({"detail": "Свій транспорт: відгук про власну компанію не залишають."})
    access.require(request.user, "review")  # посада: керівник або логіст (companies/roles.py)
    values = _clean(request.data)
    order = trip.allocation.order
    with transaction.atomic():
        locked = Trip.objects.select_for_update().get(pk=trip.pk)
        review = CustomerReview.objects.filter(trip=locked).first()
        if review is None:
            if locked.status != Trip.Status.DELIVERED:
                raise ValidationError({"detail": "Відгук можна залишити після доставки рейсу."})
            review = CustomerReview.objects.create(
                trip=locked, customer_id=order.customer_id, carrier_id=trip.allocation.carrier_id,
                author=request.user, **values,
            )
            log(request.user, "customer_review_created", review,
                f"Відгук про замовника {order.customer} за рейсом {trip.ttn_number}: {values['rating']} з 5",
                company=trip.allocation.carrier)
            notify.customer_reviewed(review, actor=request.user)
        else:
            if not review.can_edit(timezone.now()):
                raise ValidationError({"detail": f"Відгук можна змінити лише протягом {CustomerReview.EDIT_DAYS} днів."})
            old = review.rating
            for k, v in values.items():
                setattr(review, k, v)
            review.author = request.user
            review.save(update_fields=[*values, "author", "updated_at"])
            log(request.user, "customer_review_updated", review,
                f"Змінено відгук про замовника {order.customer} за рейсом {trip.ttn_number}: "
                f"{old} → {values['rating']} з 5", company=trip.allocation.carrier)
    return Response(_trip_state(request.user, trip))


def can_see_customer_reviews(user, customer: Company) -> bool:
    """Свої відгуки бачить замовник; чужі — акредитований перевізник платформи (рівень від 1)."""
    if customer.id in access.company_ids(user):
        return True
    return access.companies(user).filter(is_carrier=True).exclude(
        accreditation=Company.Accreditation.NONE).exists()


@api_view(["GET"])
def customer_reviews(request, pk):
    customer = get_object_or_404(Company.objects.filter(is_customer=True), pk=pk)
    if not can_see_customer_reviews(request.user, customer):
        if access.companies(request.user).filter(is_carrier=True).exists():
            return Response({"detail": NOT_ACCREDITED, "code": "not_accredited"}, status=403)
        return Response({"detail": "Не знайдено."}, status=404)
    own = customer.id in access.company_ids(request.user)
    reviews = (CustomerReview.objects.filter(customer=customer)
               .select_related("carrier", "trip__allocation__order").order_by("-created_at")[:100])
    return Response({
        "customer": {"id": customer.id, "title": str(customer)},
        "rating": customer_rating(customer.id),
        "criteria": criteria_labels(),
        "can_reply": own,
        "reviews": [review_data(r, show_carrier=own) for r in reviews],
    })


@api_view(["POST"])
def customer_review_reply(request, pk):
    """Відповідь замовника на відгук про себе: один раз, текст до REPLY_MAX символів."""
    ids = access.company_ids(request.user)
    review = get_object_or_404(CustomerReview.objects.filter(customer_id__in=ids), pk=pk)
    access.require_writable(request.user)
    text = str(request.data.get("text") or "").strip()
    if not text:
        raise ValidationError({"text": "Напишіть відповідь."})
    if len(text) > CustomerReview.REPLY_MAX:
        raise ValidationError({"text": f"Відповідь — до {CustomerReview.REPLY_MAX} символів."})
    with transaction.atomic():
        locked = CustomerReview.objects.select_for_update().get(pk=review.pk)
        if locked.replied_at is not None:
            raise ValidationError({"detail": "На цей відгук уже є відповідь: відповісти можна лише один раз."})
        locked.reply, locked.replied_at, locked.reply_author = text, timezone.now(), request.user
        locked.save(update_fields=["reply", "replied_at", "reply_author"])
        log(request.user, "customer_review_replied", locked,
            f"Замовник {locked.customer} відповів на відгук за рейсом {locked.trip.ttn_number}",
            company=locked.customer)
        notify.customer_review_replied(locked, actor=request.user)
    locked = CustomerReview.objects.select_related("carrier", "trip__allocation__order").get(pk=locked.pk)
    return Response(review_data(locked, show_carrier=True))
