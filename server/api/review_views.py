"""Відгуки й рейтинг перевізника.

Після доставки рейсу замовник ставить перевізнику оцінку 1–5 і короткий коментар: один відгук
на рейс, змінити можна протягом 7 днів. Відгук рейсу бачать замовник і перевізник.
Список відгуків про перевізника бачить сам перевізник і замовник, якому цей перевізник
подав пропозицію або везе за договором. Назву замовника-автора бачить лише сам перевізник:
іншим не розкриваємо, хто з ким працює.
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
from orders.models import Order
from trips.models import Review, Trip, carrier_rating

from . import access

COMMENT_MAX = 500


def review_data(review: Review, show_customer: bool) -> dict:
    trip = review.trip
    data = {
        "id": review.id,
        "rating": review.rating,
        "comment": review.comment,
        "created_at": review.created_at,
        "updated_at": review.updated_at,
        "editable_until": review.editable_until,
        "cargo_name": trip.allocation.order.cargo_name,
    }
    if show_customer:
        data |= {"customer": str(review.customer), "ttn_number": trip.ttn_number, "trip_id": trip.id}
    return data


def _trip_state(user, trip: Trip) -> dict:
    ids = access.company_ids(user)
    order = trip.allocation.order
    is_customer = order.customer_id in ids
    review = Review.objects.filter(trip=trip).select_related("customer", "trip__allocation__order").first()
    delivered = trip.status == Trip.Status.DELIVERED
    return {
        "review": review_data(review, show_customer=True) if review else None,
        "can_write": is_customer and delivered and review is None and access.can(user, "review"),
        "can_edit": is_customer and review is not None and review.can_edit() and access.can(user, "review"),
        "is_customer": is_customer,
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


def _clean(data) -> tuple[int, str]:
    try:
        rating = int(data.get("rating"))
    except (TypeError, ValueError):
        rating = 0
    if not 1 <= rating <= 5:
        raise ValidationError({"rating": "Оцінка — від 1 до 5."})
    comment = str(data.get("comment") or "").strip()
    if len(comment) > COMMENT_MAX:
        raise ValidationError({"comment": f"Коментар — до {COMMENT_MAX} символів."})
    return rating, comment


@api_view(["GET", "POST"])
def trip_review(request, pk):
    trip = _visible_trip(request.user, pk)
    if request.method == "GET":
        return Response(_trip_state(request.user, trip))

    access.require_writable(request.user)
    order = trip.allocation.order
    if order.customer_id not in access.company_ids(request.user):
        raise PermissionDenied("Відгук про перевізника залишає замовник.")
    access.require(request.user, "review")  # посада: керівник або логіст (companies/roles.py)
    rating, comment = _clean(request.data)
    with transaction.atomic():
        locked = Trip.objects.select_for_update().get(pk=trip.pk)
        review = Review.objects.filter(trip=locked).first()
        if review is None:
            if locked.status != Trip.Status.DELIVERED:
                raise ValidationError({"detail": "Відгук можна залишити після доставки рейсу."})
            review = Review.objects.create(
                trip=locked, carrier_id=trip.allocation.carrier_id, customer_id=order.customer_id,
                author=request.user, rating=rating, comment=comment,
            )
            log(request.user, "review_created", review,
                f"Відгук про перевізника {trip.allocation.carrier} за рейсом {trip.ttn_number}: {rating} з 5",
                company=order.customer)
        else:
            if not review.can_edit(timezone.now()):
                raise ValidationError({"detail": f"Відгук можна змінити лише протягом {Review.EDIT_DAYS} днів."})
            old = review.rating
            review.rating, review.comment, review.author = rating, comment, request.user
            review.save(update_fields=["rating", "comment", "author", "updated_at"])
            log(request.user, "review_updated", review,
                f"Змінено відгук про перевізника {trip.allocation.carrier} за рейсом {trip.ttn_number}: "
                f"{old} → {rating} з 5", company=order.customer)
    return Response(_trip_state(request.user, trip))


def can_see_carrier_reviews(user, carrier: Company) -> bool:
    """Свої відгуки бачить перевізник; чужі — замовник, якому перевізник подав пропозицію
    або з яким має договір."""
    ids = access.company_ids(user)
    if carrier.id in ids:
        return True
    return Order.objects.filter(customer_id__in=ids).filter(
        Q(offers__carrier=carrier) | Q(allocations__carrier=carrier)
    ).exists()


@api_view(["GET"])
def carrier_reviews(request, pk):
    carrier = get_object_or_404(Company.objects.filter(is_carrier=True), pk=pk)
    if not can_see_carrier_reviews(request.user, carrier):
        return Response({"detail": "Не знайдено."}, status=404)
    own = carrier.id in access.company_ids(request.user)
    reviews = (Review.objects.filter(carrier=carrier)
               .select_related("customer", "trip__allocation__order").order_by("-created_at")[:100])
    return Response({
        "carrier": {"id": carrier.id, "title": str(carrier)},
        "rating": carrier_rating(carrier.id),
        "reviews": [review_data(r, show_customer=own) for r in reviews],
    })
