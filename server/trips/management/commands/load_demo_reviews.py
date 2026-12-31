"""Демо-відгуки замовника про перевізників для перевірки рейтингу (лише демо-компанії на «.example»).

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_reviews
Повторний запуск нічого не дублює. Частина доставлених рейсів лишається без відгуку —
щоб замовник міг поставити оцінку сам.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from trips.models import Review, Trip

# Рейс «№ замовлення/№ рейсу» → (оцінка, коментар, критерії: вчасність, стан вантажу, документи —
# None: не оцінено, як у старих
# відгуках). Тексти — тестові, для перевірки екрана.
DEMO = {
    "1036/01": (5, "Демо-відгук: приїхали вчасно, документи в порядку.", (5, 5, 5)),
    "1036/02": (4, "Демо-відгук: невелике запізнення на вивантаження, попередили заздалегідь.", (3, 5, 5)),
    "1042/01": (5, "Демо-відгук: без зауважень.", None),
    "1042/02": (3, "Демо-відгук: довго чекали на завантаження, водій не відповідав на дзвінки.", (2, 4, 4)),
}


class Command(BaseCommand):
    help = "Демо-відгуки про перевізників за доставленими демо-рейсами"

    @transaction.atomic
    def handle(self, *args, **options):
        created = 0
        # № ТТН тепер у серії відправника (хвиля 5) — шукаємо за № замовлення й рейсу в ньому
        trips = Trip.objects.filter(
            allocation__order__number__in=[1036, 1042], status=Trip.Status.DELIVERED,
        ).select_related(
            "allocation__order")
        for trip in (t for t in trips if t.order_ref in DEMO):
            rating, comment, criteria = DEMO[trip.order_ref]
            scores = dict(zip((k for k, _ in Review.CRITERIA), criteria or (None, None, None)))
            _, new = Review.objects.get_or_create(trip=trip, defaults={
                "carrier_id": trip.allocation.carrier_id, "customer_id": trip.allocation.order.customer_id,
                "rating": rating, "comment": comment, **scores,
            })
            created += new
        self.stdout.write(self.style.SUCCESS(f"Демо-відгуків: {created}"))
