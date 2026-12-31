"""Переадресація й переїзд рейсу в дорозі (docs/exception-processes.md, розділ 2; хвиля 2, задача 2.6).

Це види того самого «Запиту на зміну рейсу» (trips/change_services.py, ПС-21):
- **Переадресація** — інший одержувач і його точка вивантаження (трейдер перепродав партію).
- **Переїзд** — інша точка тих самих сторін: на вивантаженні — інша точка того самого одержувача
  (термінал переповнений); на завантаженні — інший склад відправника (зерно скінчилося), лише до виїзду.

Правила:
- Подає лише замовник (він сторона договору з перевізником, розділ 2.2). Точка — з довідника.
  Згоду нового одержувача платформа не перевіряє (ПС-7): він отримує сповіщення й може відмовити (розділ 6.4).
- Доплата — з ПДВ (як ставка в договорі), за тонну або за рейс; без доплати — теж можна.
- Погоджує перевізник: з доплатою — керівник або логіст (диспетчер сум не бачить, ПС-6), без доплати — й
  диспетчер. Перевізник може один раз запропонувати свою доплату — тоді погоджує замовник.
- Строк відповіді (розділ 2.5): машина виїхала із завантаження — 30 хв, ще ні — 2 год. Мовчання —
  запит протерміновано, машина їде за первинним маршрутом (розділ 2.3.4).
- Після погодження: рейс отримує власну точку й/або одержувача поверх замовлення; після завантаження це
  відмітка до тієї самої ТТН (ПС-22); формується додаткова угода до договору-заявки (підпис — кнопкою,
  поки без Вчасно); старий одержувач втрачає доступ до рейсу й геолокації, публічне посилання на трекінг
  вимикається; водій бачить нову адресу; ETA перераховується. Якщо машина вже стояла на старій точці,
  простій там понад норму рахується й показується в додатковій угоді окремим рядком (розділ 2.5).
- Плата платформи (10 грн/т, рішення 29.12) від доплати не залежить: рахується з тонн, а не з фрахту.
"""

import datetime
import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import log
from companies.models import Company
from notifications import events as notify
from notifications.driver import notify_driver
from orders.models import num
from points.models import Point, PointLink

from .models import Trip, TripChangeRequest, TripEvent

logger = logging.getLogger(__name__)

R = TripChangeRequest
S = Trip.Status

# Коли можна подати: переадресація й переїзд на вивантаженні — до доставки (і в черзі старої точки);
# переїзд на завантаженні — доки машина не виїхала від відправника.
ROUTE_STATUSES = [S.PLANNED, S.LOADING, S.IN_TRANSIT, S.UNLOADING]
LOADING_STATUSES = [S.PLANNED, S.LOADING]

# Строк відповіді (розділ 2.5)
ANSWER_IN_TRANSIT = datetime.timedelta(minutes=30)
ANSWER_BEFORE_DEPARTURE = datetime.timedelta(hours=2)


def answer_window(trip: Trip) -> datetime.timedelta:
    return ANSWER_IN_TRANSIT if trip.departed_loading_at is not None else ANSWER_BEFORE_DEPARTURE


def _clean(text) -> str:
    return " ".join(str(text or "").split())


def _point_label(p) -> str:
    return f"{p.name}, {p.address}" if p else ""


def _money(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        d = Decimal(str(value).replace(",", ".").replace(" ", ""))
    except Exception:  # noqa: BLE001 — будь-яке нечислове значення
        raise ValidationError("Доплата має бути числом.") from None
    if d < 0:
        raise ValidationError("Доплата не може бути від'ємною.")
    if d > Decimal("1000000"):
        raise ValidationError("Доплата завелика — перевірте суму.")
    return d.quantize(Decimal("0.01"))


# Умова додаткової угоди для доплати за тонну (рішення 29.12.2026, хвиля 3): у рахунок іде вага за умовами
# договору (billing.services — після вивантаження), тож у документі це сказано прямо.
PER_T_FINAL_TERMS = "Доплата за тонну остаточно — за вагою на вивантаженні (талон зважування одержувача)."


def surcharge_terms(unit: str) -> str:
    return PER_T_FINAL_TERMS if unit == R.SurchargeUnit.PER_T else ""


def surcharge_tonnes(trip: Trip) -> Decimal:
    """Тонни для доплати за тонну: фактично завантажено, а до завантаження — план рейсу."""
    return trip.loaded_t or trip.planned_t or Decimal(0)


def surcharge_total(trip: Trip, unit: str, rate: Decimal | None) -> Decimal | None:
    if not rate:
        return None
    if unit == R.SurchargeUnit.PER_T:
        return (rate * surcharge_tonnes(trip)).quantize(Decimal("0.01"))
    return rate.quantize(Decimal("0.01"))


def _set_surcharge(req: TripChangeRequest, trip: Trip, unit: str, rate) -> None:
    rate = _money(rate)
    if rate:
        if unit not in R.SurchargeUnit.values:
            raise ValidationError("Оберіть, як рахується доплата: за тонну чи за рейс.")
        req.surcharge_unit, req.surcharge_rate = unit, rate
        req.surcharge_amount = surcharge_total(trip, unit, rate)
    else:
        req.surcharge_unit, req.surcharge_rate, req.surcharge_amount = "", None, None


def _check_point(point: Point, stage: str) -> None:
    if not point.is_active:
        raise ValidationError("Ця точка не працює.")
    if stage == R.Stage.UNLOADING and not point.for_unloading:
        raise ValidationError("У цій точці не вивантажують.")
    if stage == R.Stage.LOADING and not point.for_loading:
        raise ValidationError("У цій точці не завантажують.")


def pending_route(trip: Trip) -> TripChangeRequest | None:
    return trip.change_requests.filter(kind__in=R.ROUTE_KINDS, state=R.State.PENDING).first()


@transaction.atomic
def request_route_change(trip: Trip, company, *, kind: str, stage: str, point: Point, reason: str,
                         consignee: Company | None = None, surcharge_unit: str = "", surcharge_rate=None,
                         extra_km=None, point_note: str = "", user=None, now=None) -> TripChangeRequest:
    """Замовник просить змінити маршрут рейсу. Перевізник погоджує протягом строку (розділ 2.5)."""
    from .change_services import _base  # спільна основа запиту (причина, позиція машини, один запит виду)

    now = now or timezone.now()
    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if kind not in R.ROUTE_KINDS:
        raise ValidationError("Невідомий вид зміни маршруту.")
    if pending_route(trip) is not None:
        raise ValidationError("Запит на зміну маршруту за цим рейсом уже чекає відповіді.")
    if kind == R.Kind.REDIRECT:
        stage = R.Stage.UNLOADING
    if stage not in R.Stage.values:
        raise ValidationError("Оберіть, що змінюється: пункт навантаження чи розвантаження.")

    if stage == R.Stage.LOADING:
        if trip.status not in LOADING_STATUSES or trip.departed_loading_at is not None:
            raise ValidationError("Переїзд на завантаженні можливий лише доки машина не виїхала від відправника.")
        old_point = trip.cur_loading_point
    else:
        if trip.status not in ROUTE_STATUSES:
            raise ValidationError(f"Змінити пункт розвантаження вже не можна: рейс «{trip.get_status_display()}».")
        old_point = trip.cur_unloading_point
    _check_point(point, stage)
    if point.pk == old_point.pk:
        raise ValidationError("Це та сама точка, що й зараз.")
    other = trip.cur_unloading_point if stage == R.Stage.LOADING else trip.cur_loading_point
    if point.pk == other.pk:
        raise ValidationError("Пункти навантаження й розвантаження збігаються.")

    old_consignee = trip.cur_consignee
    if kind == R.Kind.REDIRECT:
        if consignee is None:
            raise ValidationError("Оберіть нового вантажоодержувача.")
        if consignee.pk == old_consignee.pk:
            raise ValidationError("Одержувач той самий — це переїзд на іншу точку, а не переадресація.")
        if not consignee.is_consignee:
            raise ValidationError(f"{consignee} не зареєстрована на платформі як вантажоодержувач.")
        if consignee.blocked_at is not None:
            raise ValidationError(f"{consignee} заблоковано оператором платформи.")
    else:
        consignee = None

    req = _base(trip, kind, company, R.Side.CUSTOMER, reason, user, now)
    req.stage = stage
    req.old_point, req.new_point = old_point, point
    if consignee is not None:
        req.old_consignee, req.new_consignee = old_consignee, consignee
    req.point_note = _clean(point_note)[:500]
    if extra_km not in (None, ""):
        try:
            km = int(extra_km)
        except (TypeError, ValueError):
            raise ValidationError("Додатковий пробіг — ціле число кілометрів.") from None
        if km < 0 or km > 5000:
            raise ValidationError("Додатковий пробіг має бути від 0 до 5000 км.")
        req.extra_km = km
    _set_surcharge(req, trip, surcharge_unit, surcharge_rate)
    req.proposed_rate = req.surcharge_rate
    label = "Пункт навантаження" if stage == R.Stage.LOADING else "Пункт розвантаження"
    req.changes = [{"field": f"{stage}_point", "label": label,
                    "old": _point_label(old_point), "new": _point_label(point)}]
    if consignee is not None:
        req.changes.append({"field": "consignee", "label": "Вантажоодержувач",
                            "old": str(old_consignee), "new": str(consignee)})
    req.approver_side = R.Side.CARRIER
    req.deadline = now + answer_window(trip)
    req.save()
    log(user, "trip_change_requested", req, f"{req.get_kind_display()}: {req.summary()}"[:300], company=company)
    notify.change_requested(req, actor=user)
    return req


@transaction.atomic
def counter_offer(req: TripChangeRequest, rate, unit: str = "", user=None, note: str = "",
                  now=None) -> TripChangeRequest:
    """Перевізник один раз пропонує свою доплату (розділ 2.3.2). Далі погоджує або відхиляє замовник."""
    from .change_services import _pending

    now = now or timezone.now()
    req = _pending(req)
    if not req.is_route_change:
        raise ValidationError("Свою доплату можна запропонувати лише на переадресацію чи переїзд.")
    if req.approver_side != R.Side.CARRIER:
        raise ValidationError("Зараз відповідає замовник.")
    if req.countered_at is not None:
        raise ValidationError("Свою доплату можна запропонувати лише один раз.")
    trip = Trip.objects.select_for_update().get(pk=req.trip_id)
    rate = _money(rate)
    if not rate:
        raise ValidationError("Вкажіть доплату, на яку ви згодні.")
    if req.has_surcharge and rate == req.surcharge_rate and (unit or req.surcharge_unit) == req.surcharge_unit:
        raise ValidationError("Це та сама доплата — просто погодьте запит.")
    _set_surcharge(req, trip, unit or req.surcharge_unit or R.SurchargeUnit.PER_TRIP, rate)
    req.countered_at, req.countered_by = now, user
    req.decision_note = _clean(note)[:500]
    req.approver_side = R.Side.CUSTOMER
    req.deadline = now + answer_window(trip)
    req.save()
    log(user, "trip_change_countered", req, f"{req.get_kind_display()}: зустрічна доплата", company=trip.carrier)
    notify.change_countered(req, actor=user)
    return req


def _next_addendum_number(req: TripChangeRequest) -> str:
    a = req.trip.allocation
    base = a.contract_number or f"{req.trip.order.number}-{a.pk}"
    done = R.objects.filter(trip__allocation=a).exclude(addendum_number="").count()
    return f"{base}/ДУ-{done + 1}"[:40]


def _idle_at_old_point(trip: Trip, stage: str, now) -> tuple[Decimal | None, Decimal | None]:
    """Машина вже стояла на старій точці: простій понад норму там (розділ 2.5) — години й сума."""
    from .services import _idle_point  # та сама формула простою, що й у рахунку (норма, округлення до 15 хв)

    a = trip.allocation  # норма й ставка простою — з договору-заявки (узгодження, хвиля 5)
    if stage == "loading":
        data = _idle_point(trip.arrived_loading_at, now, a.loading_free_hours, a.loading_idle_rate)
    else:  # машина виїжджає зі старої точки зараз — простій там рахується до цієї миті
        data = _idle_point(trip.arrived_unloading_at, now, a.unloading_free_hours, a.unloading_idle_rate)
    hours, amount = data.get("over_hours"), data.get("amount")
    if not hours:
        return None, None
    return hours, amount


def apply_route(req: TripChangeRequest, trip: Trip, user, now) -> None:
    """Погоджену зміну маршруту виконати в рейсі (викликається з change_services._apply)."""
    stage = req.stage
    if stage == R.Stage.LOADING:
        if trip.status not in LOADING_STATUSES or trip.departed_loading_at is not None:
            raise ValidationError("Машина вже виїхала від відправника: переїзд на завантаженні виконати не можна.")
        if trip.arrived_loading_at is not None:
            req.idle_hours, req.idle_amount = _idle_at_old_point(trip, "loading", now)
            # Машина їде на інший склад: «прибув на завантаження» — заново, на новій точці
            trip.arrived_loading_at = None
            trip.status = S.PLANNED
        trip.loading_point_override = req.new_point
        trip.loading_note_override = req.point_note
    else:
        if trip.status not in ROUTE_STATUSES:
            raise ValidationError(f"Рейс уже «{trip.get_status_display()}»: змінити пункт розвантаження не можна.")
        if trip.status == S.UNLOADING:
            req.idle_hours, req.idle_amount = _idle_at_old_point(trip, "unloading", now)
            trip.arrived_unloading_at = None
            trip.status = S.IN_TRANSIT
        trip.unloading_point_override = req.new_point
        trip.unloading_note_override = req.point_note
        if req.new_consignee_id:
            trip.consignee_override = req.new_consignee
    trip.save()
    if trip.status == S.IN_TRANSIT:
        from tracking.services import estimate_eta  # трекінг — модуль поверх рейсів

        eta = estimate_eta(trip)
        if eta is not None and eta != trip.eta_unloading_at:
            trip.eta_unloading_at = eta
            trip.save(update_fields=["eta_unloading_at"])

    # Старий одержувач більше не бачить рейс: публічне посилання на трекінг, яке він міг роздати, вимикаємо
    if req.new_consignee_id:
        from tracking.models import ShareLink

        ShareLink.objects.filter(trip=trip).delete()
    # Хто з точки вантажить чи приймає — пов'язаний з нею в довіднику (Д-1)
    order = trip.order
    PointLink.ensure(req.new_point, order.customer, PointLink.Source.ORDER)
    PointLink.ensure(req.new_point, req.new_consignee if req.new_consignee_id else
                     (order.shipper if stage == R.Stage.LOADING else trip.cur_consignee), PointLink.Source.ORDER)

    req.after_loading = trip.ttn_data is not None
    if req.has_surcharge or req.idle_amount:
        req.addendum_number = _next_addendum_number(req)
    text = f"{req.get_kind_display()}: {req.summary()}. Причина: {req.reason}"
    if req.has_surcharge:
        text += f". Доплата погоджена ({req.get_surcharge_unit_display().lower()})"
    TripEvent.objects.create(trip=trip, kind=TripEvent.Kind.NOTE, at=now, created_by=user,
                             note=text[:300], lat=req.lat, lng=req.lng)
    _notify_driver(req, trip)


def _notify_driver(req: TripChangeRequest, trip: Trip) -> None:
    """Водію — нова адреса одразу після погодження (розділ 2.5): банер на сторінці водія й push на телефон
    (notifications.driver). Звук — лише якщо змінюється маршрут чи час (рішення 29.12.2026, хвиля 2): тут змінюється
    точка, тож звук є; сама примітка чи одержувач без нової точки звуку не дали б. Сторінка водія однаково показує
    нову адресу й позначку «Маршрут змінено»."""
    if trip.driver_id is None:
        return
    point = req.new_point
    where = "завантаження" if req.stage == R.Stage.LOADING else "вивантаження"
    text = f"Маршрут змінено (ТТН {trip.ttn_number}): нова точка {where} — {point.name}, {point.address}."
    if req.new_consignee_id:
        text += f" Новий одержувач: {req.new_consignee}."
    if req.point_note:
        text += f" Примітка: {req.point_note}"
    try:
        notify_driver(trip, "route_changed", text, sound=req.new_point_id != req.old_point_id)
    except Exception:  # noqa: BLE001 — сповіщення водію не має зривати погодження
        logger.exception("Не вдалося сповістити водія рейсу %s про зміну маршруту", trip.ttn_number)


# --- Додаткова угода до договору-заявки ------------------------------------------------------

@transaction.atomic
def sign_addendum(req: TripChangeRequest, side: str, user=None, now=None) -> TripChangeRequest:
    """Підпис додаткової угоди (імітація КЕП, як договір-заявка): замовник і перевізник, у будь-якому порядку."""
    now = now or timezone.now()
    req = R.objects.select_for_update().select_related("trip__allocation").get(pk=req.pk)
    if not req.addendum_number:
        raise ValidationError("Додаткової угоди за цим запитом немає.")
    field = {"customer": "addendum_customer_signed_at", "carrier": "addendum_carrier_signed_at"}.get(side)
    if field is None:
        raise ValidationError("Невідома сторона.")
    if getattr(req, field) is not None:
        raise ValidationError("Ви вже підписали цю додаткову угоду.")
    setattr(req, field, now)
    req.save(update_fields=[field])
    trip = req.trip
    company = trip.order.customer if side == "customer" else trip.carrier
    done = " Підписано обома сторонами." if req.addendum_signed else ""
    log(user, "addendum_signed", req, f"Додаткову угоду {req.addendum_number} підписав "
        f"{'замовник' if side == 'customer' else 'перевізник'} ({company}).{done}", company=company)
    notify.addendum_signed(req, side, actor=user)
    return req


def mark_driver_seen(trips, now=None) -> int:
    """Водій відкрив сторінку з новим маршрутом — диспетчер бачить «прочитано» (розділ 2.5)."""
    now = now or timezone.now()
    return R.objects.filter(trip__in=trips, kind__in=R.ROUTE_KINDS, applied_at__isnull=False,
                            driver_seen_at__isnull=True).update(driver_seen_at=now)


def surcharge_text(req: TripChangeRequest) -> str:
    """«1 200 грн за рейс» / «50 грн/т × 25 т = 1 250 грн» — для сповіщень і документа."""
    if not req.has_surcharge:
        return "без доплати"
    if req.surcharge_unit == R.SurchargeUnit.PER_T:
        return (f"{num(req.surcharge_rate)} грн/т × {num(surcharge_tonnes(req.trip))} т = "
                f"{num(req.surcharge_amount)} грн з ПДВ")
    return f"{num(req.surcharge_rate)} грн за рейс з ПДВ"


# --- Пропозиція складу змінити маршрут (розділ 2.2; рішення 29.12.2026) ----------------------------
# Одержувач чи відправник пропонує замовнику; запит перевізнику подає вже замовник (з підставленими даними).

def proposal_modes(trip: Trip, side: str) -> list[str]:
    """Що може запропонувати сторона: одержувач — іншу точку вивантаження чи іншого одержувача; відправник —
    те саме, а до виїзду машини — й іншу свою точку завантаження."""
    if trip.status not in ROUTE_STATUSES:
        return []
    modes = ["redirect", "relocate_unloading"]
    if side == "shipper" and trip.status in LOADING_STATUSES and trip.departed_loading_at is None:
        modes.append("relocate_loading")
    return modes


@transaction.atomic
def propose_route(trip: Trip, company, side: str, *, kind: str, stage: str, point: Point, reason: str,
                  consignee: Company | None = None, user=None):
    """Склад пропонує замовнику змінити маршрут. Рейс не змінюється, перевізник нічого не отримує."""
    from .proposal_models import TripRouteProposal as TP

    trip = Trip.objects.select_for_update().get(pk=trip.pk)
    if side not in TP.Side.values:
        raise ValidationError("Запропонувати зміну маршруту може відправник або одержувач рейсу.")
    if kind not in R.ROUTE_KINDS:
        raise ValidationError("Невідомий вид зміни маршруту.")
    if kind == R.Kind.REDIRECT:
        stage = R.Stage.UNLOADING
    mode = "redirect" if kind == R.Kind.REDIRECT else f"relocate_{stage}"
    modes = proposal_modes(trip, side)
    if not modes:
        raise ValidationError(f"Змінити маршрут уже не можна: рейс «{trip.get_status_display()}».")
    if mode not in modes:
        raise ValidationError("Іншу точку завантаження може запропонувати лише відправник і лише до виїзду машини.")
    reason = _clean(reason)
    if len(reason) < 3:
        raise ValidationError("Вкажіть причину — замовник побачить її в сповіщенні.")
    _check_point(point, stage)
    old_point = trip.cur_loading_point if stage == R.Stage.LOADING else trip.cur_unloading_point
    if point.pk == old_point.pk:
        raise ValidationError("Це та сама точка, що й зараз.")
    if kind == R.Kind.REDIRECT:
        if consignee is None:
            raise ValidationError("Оберіть нового вантажоодержувача.")
        if consignee.pk == trip.cur_consignee_id:
            raise ValidationError("Одержувач той самий — оберіть «інша точка того самого одержувача».")
        if not consignee.is_consignee or consignee.blocked_at is not None:
            raise ValidationError(f"{consignee} не може бути вантажоодержувачем на платформі.")
    else:
        consignee = None
    if TP.objects.filter(trip=trip, company=company, state=TP.State.OPEN).exists():
        raise ValidationError("Ваша попередня пропозиція за цим рейсом ще чекає рішення замовника.")
    proposal = TP.objects.create(trip=trip, company=company, side=side, proposed_by=user, kind=kind, stage=stage,
                                 new_point=point, new_consignee=consignee, reason=reason[:500])
    log(user, "route_proposed", proposal, f"Пропозиція замовнику: {proposal.get_kind_display().lower()} рейсу "
        f"{trip.ttn_number} — {point.name}. Причина: {proposal.reason}"[:300], company=company)
    notify.route_proposed(proposal, actor=user)
    return proposal


def _open_proposal(proposal):
    from .proposal_models import TripRouteProposal as TP

    proposal = TP.objects.select_for_update().get(pk=proposal.pk)
    if not proposal.is_open:
        raise ValidationError("Цю пропозицію вже опрацьовано.")
    return proposal


@transaction.atomic
def dismiss_proposal(proposal, user=None, note: str = "", now=None):
    """Замовник відхиляє пропозицію складу (з коментарем або без) — автору сповіщення."""
    proposal = _open_proposal(proposal)
    proposal.state = proposal.State.DISMISSED
    proposal.answered_at, proposal.answered_by = now or timezone.now(), user
    proposal.answer_note = _clean(note)[:500]
    proposal.save()
    log(user, "route_proposal_dismissed", proposal, f"Відхилено пропозицію {proposal.company} змінити маршрут "
        f"рейсу {proposal.trip.ttn_number}", company=proposal.trip.order.customer)
    notify.route_proposal_answered(proposal, actor=user)
    return proposal


def use_proposal(proposal, req: TripChangeRequest, user=None, now=None):
    """Замовник подав запит перевізнику за пропозицією складу (в тій самій транзакції, що й запит)."""
    proposal = _open_proposal(proposal)
    proposal.state = proposal.State.USED
    proposal.request = req
    proposal.answered_at, proposal.answered_by = now or timezone.now(), user
    proposal.save()
    notify.route_proposal_answered(proposal, actor=user)
    return proposal
