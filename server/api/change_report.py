"""Реєстр «Запити на зміну рейсу» в Excel (docs/exception-processes.md, розділ 0.4; задачі 2.6 і 2.8).

Адреса — /api/reports/changes/ (реєстр підключено в report_views.REPORTS). Рядки — запити за рейсами,
які користувач може відкрити (access.trips): заміни машини чи водія, скасування, переадресації й переїзди.
Фільтри: date_from, date_to — дата подання (РРРР-ММ-ДД); kind — види через кому; state — стани через кому;
trip — id рейсу. Суми (компенсація, доплата, простій на попередній точці) — лише тим, хто бачить ціну
фрахту цього рейсу; диспетчер отримує файл без стовпців із грошима.
"""

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from trips.models import TripChangeRequest

from . import access
from .export import DATETIME, HOURS, INT, PERCENT, UAH, Col, Export, Sheet

R = TripChangeRequest
CHUNK = 500


def _list(params, key, allowed) -> list[str]:
    values = [v for v in (params.get(key) or "").split(",") if v]
    unknown = set(values) - set(allowed)
    if unknown:
        raise ValidationError({"detail": f"Невідоме значення {key}: {', '.join(sorted(unknown))}."})
    return values


def changes_report(request) -> Export:
    from .report_views import _date, _sees_money  # спільні перевірки реєстрів

    user, params = request.user, request.query_params
    qs = R.objects.filter(trip__in=access.trips(user)).select_related(
        "trip__allocation__order__customer", "trip__allocation__carrier", "requested_company", "requested_by",
        "decided_by", "new_consignee",
    )
    if kinds := _list(params, "kind", R.Kind.values):
        qs = qs.filter(kind__in=kinds)
    if states := _list(params, "state", R.State.values):
        qs = qs.filter(state__in=states)
    if (params.get("trip") or "").isdigit():
        qs = qs.filter(trip_id=int(params["trip"]))
    if d := _date(params, "date_from"):
        qs = qs.filter(created_at__date__gte=d)
    if d := _date(params, "date_to"):
        qs = qs.filter(created_at__date__lte=d)
    qs = qs.order_by("-created_at", "-id")
    money = _sees_money(user)

    cols = [
        Col("Подано", DATETIME), Col("ТТН", width=16), Col("Замовлення", INT), Col("Вид", width=22),
        Col("Що змінюється (було → стало)", width=40), Col("Причина", width=30), Col("Хто запросив", width=24),
        Col("Погоджує", width=12), Col("Стан", width=14), Col("Відповісти до", DATETIME), Col("Відповіли", DATETIME),
        Col("Хто відповів", width=20), Col("Коментар до відповіді", width=30), Col("Виконано в рейсі", DATETIME),
        Col("Відмітка до ТТН", width=9), Col("Додатковий пробіг, км", INT), Col("Доплата", width=10),
        Col("Додаткова угода №", width=18), Col("ДУ підписав замовник", DATETIME),
        Col("ДУ підписав перевізник", DATETIME), Col("Водій відкрив новий маршрут", DATETIME),
        Col("Простій на попередній точці, год", HOURS),
    ]
    if money:
        cols += [Col("Доплата, грн за одиницю (з ПДВ)", UAH), Col("Доплата за рейс, грн (з ПДВ)", UAH),
                 Col("Простій на попередній точці, грн", UAH), Col("Компенсація холостої подачі, %", PERCENT),
                 Col("Компенсація холостої подачі, грн", UAH)]

    def person(u):
        return (" ".join(p for p in (u.first_name, u.last_name) if p) or u.email) if u else ""

    def local(v):
        return timezone.localtime(v) if v else None

    def rows():
        for r in qs.iterator(chunk_size=CHUNK):
            t = r.trip
            row = [
                local(r.created_at), t.ttn_number, t.allocation.order.number, r.get_kind_display(), r.summary(),
                r.reason, f"{r.requested_company}{f' ({person(r.requested_by)})' if r.requested_by_id else ''}",
                r.get_approver_side_display() if r.approver_side else "—", r.get_state_display(), local(r.deadline),
                local(r.decided_at), person(r.decided_by), r.decision_note, local(r.applied_at),
                "так" if r.after_loading and r.applied_at else "", r.extra_km,
                r.get_surcharge_unit_display() if r.has_surcharge else "", r.addendum_number,
                local(r.addendum_customer_signed_at), local(r.addendum_carrier_signed_at),
                local(r.driver_seen_at) if t.allocation.carrier_id in access.company_ids(user) else None,
                r.idle_hours,
            ]
            if money:
                if access.sees_freight_price(user, t.allocation.order, t.allocation):
                    row += [r.surcharge_rate, r.surcharge_amount, r.idle_amount, r.compensation_percent,
                            r.compensation_amount]
                else:
                    row += [None] * 5
            yield row

    return Export("zapyty-na-zminu", [Sheet("Запити на зміну", cols, rows())])
