"""Демо-відгуки замовника про перевізників для перевірки рейтингу (лише демо-компанії на «.example»).

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_reviews
Повторний запуск нічого не дублює. Частина доставлених рейсів лишається без відгуку —
щоб замовник міг поставити оцінку сам.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from trips.models import Review, Trip

# ТТН → (оцінка, коментар). Тексти — тестові, для перевірки екрана.
DEMO = {
    "1036/01": (5, "Демо-відгук: приїхали вчасно, документи в порядку."),
    "1036/02": (4, "Демо-відгук: невелике запізнення на вивантаження, попередили заздалегідь."),
    "1042/01": (5, "Демо-відгук: без зауважень."),
    "1042/02": (3, "Демо-відгук: довго чекали на завантаження, водій не відповідав на дзвінки."),
}


class Command(BaseCommand):
    help = "Демо-відгуки про перевізників за доставленими демо-рейсами"

    @transaction.atomic
    def handle(self, *args, **options):
        created = 0
        trips = Trip.objects.filter(ttn_number__in=DEMO, status=Trip.Status.DELIVERED).select_related(
            "allocation__order")
        for trip in trips:
            rating, comment = DEMO[trip.ttn_number]
            _, new = Review.objects.get_or_create(trip=trip, defaults={
                "carrier_id": trip.allocation.carrier_id, "customer_id": trip.allocation.order.customer_id,
                "rating": rating, "comment": comment,
            })
            created += new
        self.stdout.write(self.style.SUCCESS(f"Демо-відгуків: {created}"))
