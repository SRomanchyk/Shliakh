"""Події для зовнішніх систем: запис у чергу відправлень (outbox).

Одна точка входу — ``emit(company, event, payload)``. Вона нічого не відправляє: лише після успішного
запису угоди в базу (``transaction.on_commit``) створює рядки ``WebhookDelivery`` для увімкнених підписок
компанії на цю подію. Відправляє їх окремо ``integrations.webhooks.send_due`` (команда ``send_webhooks``,
задача Celery), і лише коли на платформі ввімкнено ``INTEGRATION_WEBHOOKS_ENABLED``.

Дані подій — «тонкі»: що сталося й з яким записом (id, номер, статус, вага). Подробиці облікова система
забирає своїм ключем через ``/api/v1/…`` — так зайве (суми, телефони) не потрапляє туди, де його не
мають бачити.

Функції ``order_event``, ``trip_event``, ``invoice_event`` вирішують, яким компаніям угоди надіслати подію
(за тими самими правилами, що й ``api/access.py``), і викликаються одним рядком у сервісах.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import Event, WebhookDelivery, WebhookSubscription

log = logging.getLogger(__name__)

MAX_PAYLOAD_CHARS = 16_000  # тонкі події короткі; довше — помилка в коді, а не дані


def _plain(value):
    """Дані для JSON: Decimal → рядок (без втрати точності), дати → ISO."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _write(company_ids: list[int], event: str, payload: dict) -> int:
    subs = [s for s in WebhookSubscription.objects.filter(company_id__in=company_ids, is_active=True)
            if s.wants(event)]
    if not subs:
        return 0
    now = timezone.now()
    WebhookDelivery.objects.bulk_create([
        WebhookDelivery(subscription=s, company_id=s.company_id, event=event,
                        payload={"event": event, "occurred_at": now.isoformat(), "data": payload},
                        next_attempt_at=now)
        for s in subs
    ])
    return len(subs)


def _ids(company) -> list[int]:
    companies = company if isinstance(company, (list, tuple, set, frozenset)) else [company]
    return sorted({c if isinstance(c, int) else c.pk for c in companies if c is not None})


def _check(event: str) -> None:
    if event not in Event.values:
        raise ValueError(f"Невідома подія {event!r}")


def _later(event: str, build) -> None:
    """Після коміту: build() → (компанії, дані); записати відправлення. Помилка тут ніколи не зриває саму
    дію користувача: подія лише не запишеться (і буде в журналі сервера)."""

    def write():
        try:
            company, payload = build()
            ids, data = _ids(company), _plain(payload)
            if len(str(data)) > MAX_PAYLOAD_CHARS:
                raise ValueError(f"Подія {event}: дані задовгі")
            if ids:
                _write(ids, event, data)
        except Exception:  # noqa: BLE001 — подія для зовнішньої системи не важливіша за саму угоду
            log.exception("Не вдалося записати подію %s", event)

    transaction.on_commit(write)


def emit(company, event: str, payload: dict) -> None:
    """Записати подію для компанії (або кількох — список/множина) у чергу відправлень після коміту."""
    _check(event)
    _later(event, lambda: (company, payload))


# --- Кому з учасників угоди слати подію -----------------------------------------------------------

def order_parties(order) -> set[int]:
    """Замовник, відправник, одержувач і перевізники з частиною замовлення."""
    ids = {order.customer_id, order.shipper_id, order.consignee_id}
    ids |= set(order.allocations.values_list("carrier_id", flat=True))
    return ids


def trip_parties(trip) -> set[int]:
    """Як access.trips: замовник і перевізник — завжди; відправник — завжди (до виїзду — робота, після —
    звірка ваги); одержувач (поточний, з урахуванням переадресації) — лише коли машину завантажено."""
    order = trip.allocation.order
    ids = {order.customer_id, trip.allocation.carrier_id, order.shipper_id}
    if trip.departed_loading_at is not None:
        ids.add(trip.consignee_override_id or order.consignee_id)
    return ids


def order_event(order, event: str) -> None:
    """Учасники й дані рахуються після коміту — тоді, коли зміна вже остаточна."""
    _check(event)
    _later(event, lambda: (order_parties(order), {
        "order": {"id": order.id, "number": order.number, "status": order.status,
                  "closed_at": order.closed_at, "updated_at": order.updated_at},
    }))


def _trip_data(trip) -> dict:
    return {"id": trip.id, "ttn_number": trip.ttn_number, "order_id": trip.allocation.order_id,
            "status": trip.status, "loaded_t": trip.loaded_t, "unloaded_t": trip.unloaded_t,
            "loading_ticket": trip.loading_ticket, "unloading_ticket": trip.unloading_ticket,
            "delivered_at": trip.delivered_at, "signed_consignee_at": trip.signed_consignee_at}


def trip_event(trip, event: str) -> None:
    """Після коміту: напр. «В дорозі» вже з вагою завантаження й одержувачем серед учасників."""
    _check(event)
    _later(event, lambda: (trip_parties(trip), {"trip": _trip_data(trip)}))


def invoice_event(invoice) -> None:
    """Рахунок бачать лише виставник і платник (як billing.invoices.visible_kinds)."""
    emit([invoice.issuer_id, invoice.payer_id], Event.INVOICE_ISSUED, {
        "invoice": {"id": invoice.id, "kind": invoice.kind, "number": invoice.number, "date": invoice.date,
                    "trip_id": invoice.trip_id, "total": invoice.total},
    })
