"""Відгуки й рейтинг перевізника.

Після доставки рейсу замовник ставить перевізнику оцінку 1–5 і короткий коментар: один відгук
на рейс, змінити можна протягом 7 днів. Відгук рейсу бачать замовник і перевізник.
Список відгуків про перевізника бачать сам перевізник і всі акредитовані замовники платформи
(рішення 28.12.2026; як довідник відправників). Неакредитований замовник отримує пояснення. Назву замовника-автора бачить лише сам перевізник: іншим не розкриваємо,
хто з ким працює.

Перевізник може один раз відповісти на кожен відгук про себе; відповідь показується під
відгуком усім, хто бачить відгук. Змінити чи видалити відповідь у кабінеті не можна.

Хвиля 4: за бажанням — оцінки за критеріями (вчасність, стан вантажу, документи) на додачу до загальної;
перевізник отримує сповіщення про новий чи змінений відгук про себе (рішення 29.12.2026, хвиля 3).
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
from trips.models import Review, Trip, carrier_rating

from . import access

COMMENT_MAX = 500


def review_data(review: Review, show_customer: bool) -> dict:
    trip = review.trip
    data = {
        "id": review.id,
        "rating": review.rating,
        "criteria": {k: getattr(review, k) for k, _ in Review.CRITERIA},
        "comment": review.comment,
        "created_at": review.created_at,
        "updated_at": review.updated_at,
        "editable_until": review.editable_until,
        "cargo_name": trip.allocation.order.cargo_name,
        "reply": {"text": review.reply, "created_at": review.replied_at} if review.replied_at else None,
    }
    if show_customer:
        data |= {"customer": str(review.customer), "ttn_number": trip.ttn_number, "trip_id": trip.id}
    return data


def criteria_labels() -> list[dict]:
    return [{"key": k, "label": label} for k, label in Review.CRITERIA]


def _trip_state(user, trip: Trip) -> dict:
    ids = access.company_ids(user)
    order = trip.allocation.order
    is_customer = order.customer_id in ids
    is_carrier = trip.allocation.carrier_id in ids
    review = Review.objects.filter(trip=trip).select_related("customer", "trip__allocation__order").first()
    delivered = trip.status == Trip.Status.DELIVERED
    return {
        "review": review_data(review, show_customer=True) if review else None,
        "criteria": criteria_labels(),
        # власний транспорт: відгук сам про себе не пишуть
        "can_write": is_customer and delivered and review is None and access.can(user, "review")
        and not trip.own_fleet,
        "can_edit": is_customer and review is not None and review.can_edit() and access.can(user, "review"),
        "is_customer": is_customer,
        "can_reply": is_carrier and review is not None and review.replied_at is None,
        "rating": carrier_rating(trip.allocation.carrier_id),
    }


def _visible_trip(user, pk) -> Trip:
    """Відгук рейсу бачать лише замовник і перевізник цього рейсу; іншим — «не знайдено»."""
    ids = access.company_ids(user)
    return get_object_or_404(
        Trip.objects.select_related("allocation__order", "allocation__carrier").filter(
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
    """{rating, criteria: {punctuality, cargo_condition, documents}, comment}; критерії — необов'язкові
    (можна й плоско, без вкладеного criteria)."""
    out = {"rating": _score(data, "rating", required=True)}
    criteria = data.get("criteria") if isinstance(data.get("criteria"), dict) else data
    for k, _ in Review.CRITERIA:
        out[k] = _score(criteria, k, required=False)
    comment = str(data.get("comment") or "").strip()
    if len(comment) > COMMENT_MAX:
        raise ValidationError({"comment": f"Коментар — до {COMMENT_MAX} символів."})
    out["comment"] = comment
    return out


@api_view(["GET", "POST"])
def trip_review(request, pk):
    trip = _visible_trip(request.user, pk)
    if request.method == "GET":
        return Response(_trip_state(request.user, trip))

    access.require_writable(request.user)
    order = trip.allocation.order
    if order.customer_id not in access.company_ids(request.user):
        raise PermissionDenied("Відгук про перевізника залишає замовник.")
    if trip.own_fleet:
        raise ValidationError({"detail": "Свій транспорт: відгук про власну компанію не залишають."})
    access.require(request.user, "review")  # посада: керівник або логіст (companies/roles.py)
    values = _clean(request.data)
    rating = values["rating"]
    with transaction.atomic():
        locked = Trip.objects.select_for_update().get(pk=trip.pk)
        review = Review.objects.filter(trip=locked).first()
        if review is None:
            if locked.status != Trip.Status.DELIVERED:
                raise ValidationError({"detail": "Відгук можна залишити після доставки рейсу."})
            review = Review.objects.create(
                trip=locked, carrier_id=trip.allocation.carrier_id, customer_id=order.customer_id,
                author=request.user, **values,
            )
            log(request.user, "review_created", review,
                f"Відгук про перевізника {trip.allocation.carrier} за рейсом {trip.ttn_number}: {rating} з 5",
                company=order.customer)
            notify.carrier_reviewed(review, actor=request.user)
        else:
            if not review.can_edit(timezone.now()):
                raise ValidationError({"detail": f"Відгук можна змінити лише протягом {Review.EDIT_DAYS} днів."})
            old = review.rating
            for k, v in values.items():
                setattr(review, k, v)
            review.author = request.user
            review.save(update_fields=[*values, "author", "updated_at"])
            log(request.user, "review_updated", review,
                f"Змінено відгук про перевізника {trip.allocation.carrier} за рейсом {trip.ttn_number}: "
                f"{old} → {rating} з 5", company=order.customer)
            notify.carrier_reviewed(review, actor=request.user, updated=True)
    return Response(_trip_state(request.user, trip))


NOT_ACCREDITED_REVIEWS = ("Відгуки про перевізників бачать акредитовані замовники. "
                          "Після перевірки вашої компанії оператором вони з’являться тут.")


def can_see_carrier_reviews(user, carrier: Company) -> bool:
    """Свої відгуки бачить перевізник; чужі — акредитований замовник платформи (компанія з роллю
    «замовник» і рівнем акредитації від 1), навіть якщо ще не працював із цим перевізником."""
    ids = access.company_ids(user)
    if carrier.id in ids:
        return True
    return access.companies(user).filter(is_customer=True).exclude(
        accreditation=Company.Accreditation.NONE).exists()


@api_view(["GET"])
def carrier_reviews(request, pk):
    carrier = get_object_or_404(Company.objects.filter(is_carrier=True), pk=pk)
    if not can_see_carrier_reviews(request.user, carrier):
        if access.companies(request.user).filter(is_customer=True).exists():
            # Замовник, ще не акредитований: пояснюємо, чому списку немає
            return Response({"detail": NOT_ACCREDITED_REVIEWS, "code": "not_accredited"}, status=403)
        return Response({"detail": "Не знайдено."}, status=404)
    own = carrier.id in access.company_ids(request.user)
    reviews = (Review.objects.filter(carrier=carrier)
               .select_related("customer", "trip__allocation__order").order_by("-created_at")[:100])
    return Response({
        "carrier": {"id": carrier.id, "title": str(carrier)},
        "rating": carrier_rating(carrier.id),
        "criteria": criteria_labels(),
        "can_reply": own,
        "reviews": [review_data(r, show_customer=own) for r in reviews],
    })


@api_view(["POST"])
def review_reply(request, pk):
    """Відповідь перевізника на відгук про себе: один раз, текст до REPLY_MAX символів."""
    ids = access.company_ids(request.user)
    review = get_object_or_404(Review.objects.filter(carrier_id__in=ids), pk=pk)
    access.require_writable(request.user)
    text = str(request.data.get("text") or "").strip()
    if not text:
        raise ValidationError({"text": "Напишіть відповідь."})
    if len(text) > Review.REPLY_MAX:
        raise ValidationError({"text": f"Відповідь — до {Review.REPLY_MAX} символів."})
    with transaction.atomic():
        locked = Review.objects.select_for_update().get(pk=review.pk)
        if locked.replied_at is not None:
            raise ValidationError({"detail": "На цей відгук уже є відповідь: відповісти можна лише один раз."})
        locked.reply, locked.replied_at, locked.reply_author = text, timezone.now(), request.user
        locked.save(update_fields=["reply", "replied_at", "reply_author"])
        log(request.user, "review_replied", locked,
            f"Перевізник {locked.carrier} відповів на відгук за рейсом {locked.trip.ttn_number}",
            company=locked.carrier)
        notify.review_replied(locked, actor=request.user)
    locked = Review.objects.select_related("customer", "trip__allocation__order").get(pk=locked.pk)
    return Response(review_data(locked, show_customer=True))
