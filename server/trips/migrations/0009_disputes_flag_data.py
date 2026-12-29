"""Дані після переходу «спір — позначка, а не статус» (рішення 29.12.2026).

Правило для рейсів зі статусом «Спір»: статус відновлюється за останнім зробленим кроком рейсу —
  є «вивантажено» (delivered_at)              → Доставлено;
  є «прибув на вивантаження»                  → Розвантаження;
  є «виїхав із завантаження»                  → В дорозі;
  є «прибув на завантаження»                  → Завантаження;
  жодного кроку                               → Заплановано (на практиці не трапляється: спір
                                                відкривали лише з початку завантаження).
Поки рейс був у статусі «Спір», кроки були заблоковані, тож це той самий статус, з якого рейс
перейшов у спір.

Інше:
- позначка рейсу (open_disputes, disputed_amount) рахується за відкритими спорами;
- причина «Простій або запізнення» (delay) → «Простій понад норму» (idle);
- відкриті спори старого зразка (без відповіді другої сторони) → «Передано оператору»: їх і так
  розглядав оператор;
- події журналу «Відкрито спір» / «Спір вирішено» більше не є зміною статусу → вид «Спір».
"""

from decimal import Decimal

from django.db import migrations
from django.db.models import Count, Q, Sum

ACTIVE = ["open", "escalated", "review", "decided"]


def status_by_steps(trip) -> str:
    if trip.delivered_at:
        return "delivered"
    if trip.arrived_unloading_at:
        return "unloading"
    if trip.departed_loading_at:
        return "in_transit"
    if trip.arrived_loading_at:
        return "loading"
    return "planned"


def forwards(apps, schema_editor):
    Trip = apps.get_model("trips", "Trip")
    TripEvent = apps.get_model("trips", "TripEvent")
    Dispute = apps.get_model("trips", "Dispute")

    for trip in Trip.objects.filter(status="dispute"):
        trip.status = status_by_steps(trip)
        trip.save(update_fields=["status"])

    Dispute.objects.filter(reason="delay").update(reason="idle")
    for d in Dispute.objects.filter(state="open"):
        d.state, d.escalated_at, d.escalation_reason = "escalated", d.created_at, "manual"
        d.save(update_fields=["state", "escalated_at", "escalation_reason"])

    TripEvent.objects.filter(status="dispute").update(kind="dispute", status="")
    TripEvent.objects.filter(kind="status").filter(
        Q(note__startswith="Спір вирішено") | Q(note__startswith="Спір відхилено")
    ).update(kind="dispute", status="")

    rows = (Dispute.objects.filter(state__in=ACTIVE).values("trip_id")
            .annotate(n=Count("id"), amount=Sum("claim_amount")))
    for row in rows:
        Trip.objects.filter(pk=row["trip_id"]).update(open_disputes=row["n"],
                                                      disputed_amount=row["amount"] or Decimal("0"))


class Migration(migrations.Migration):
    dependencies = [("trips", "0008_disputes_flag")]

    # Назад не повертаємо: статус «Спір» прибрано з коду.
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
