"""Події угоди → кому яке сповіщення (С-4). Викликається з шару API й сервісів компаній ПІСЛЯ успішної дії.

Тут лише тексти й адресати; бізнес-правила живуть у сервісах. actor — хто зробив дію: йому самому
сповіщення не надсилаємо (колегам із його компанії — так).
"""

from django.utils import timezone

from companies import roles
from orders.models import num

from .models import Notification
from .services import notify, notify_companies

K = Notification.Kind


def _trip_link(trip) -> str:
    return f"/cabinet/trips/{trip.pk}"


def _order_link(order) -> str:
    return f"/cabinet/orders/{order.pk}"


# --- Замовлення й пропозиції ---------------------------------------------------------------

def offer_made(offer, actor=None):
    """Нова пропозиція → замовнику."""
    o = offer.order
    # Ставка — сума: лише посадам, що бачать суми; решта (диспетчер) — без ставки (рішення 28.12.2026)
    money = roles.users_with(o.customer, roles.MONEY)
    head = f"Нова пропозиція до замовлення №{o.number} ({o.cargo_name}): {offer.carrier}, {offer.trips} рейс(ів)"
    notify(o.customer, K.OFFER_NEW, f"{head} за ставкою {num(offer.rate)} {o.rate_suffix}",
           _order_link(o), users=money, exclude=actor)
    others = [u for u in roles.working(o.customer).values_list("user", flat=True) if u not in {m.pk for m in money}]
    if others:
        notify(o.customer, K.OFFER_NEW, head, _order_link(o), users=others, exclude=actor)


def offers_decided(accepted, allocation, rejected, actor=None):
    """Пропозицію прийнято → перевізнику; решту відхилено (обсяг розподілено) → їхнім перевізникам."""
    o = accepted.order
    notify(accepted.carrier, K.OFFER_ACCEPTED,
           f"Вашу пропозицію до замовлення №{o.number} прийнято: {allocation.trips} рейс(ів). "
           "Наступний крок — підпис договору-заявки.",
           f"/cabinet/orders/{o.pk}/contract/{allocation.pk}", exclude=actor)
    for offer in rejected:
        notify(offer.carrier, K.OFFER_REJECTED,
               f"Пропозицію до замовлення №{o.number} відхилено: обсяг замовлення вже розподілено.",
               _order_link(o), exclude=actor)


def order_closed(order, carriers, actor=None):
    """Замовлення завершено (само чи замовником) або скасовано → перевізникам з договорами й
    пропозиціями: логіст і диспетчер мають знати, що рейсів за ним більше не буде; вантажовідправнику
    й вантажоодержувачу — щоб не чекали нових машин на точках. Автоматичне завершення (actor=None) —
    ще й замовнику. Компанія в кількох ролях отримує одне сповіщення."""
    done = order.status == order.Status.COMPLETED
    if done:
        text = f"Замовлення №{order.number} ({order.cargo_name}) завершено. Нові рейси за ним не призначаються."
    else:
        text = (f"Замовлення №{order.number} ({order.cargo_name}) скасовано замовником {order.customer}: "
                f"{order.close_reason}")
    # Замовник, що сам закрив замовлення, сповіщення не отримує — і тоді, коли він ще й відправник чи одержувач
    parties = [c for c in (order.shipper, order.consignee) if c is not None
               and (actor is None or c.pk != order.customer_id)]
    to = list(carriers) + parties + ([order.customer] if actor is None else [])
    notify_companies(to, K.ORDER_CLOSED, text, _order_link(order), exclude=actor)


def contract_signed(allocation, side: str, actor=None):
    """Підпис договору-заявки: після замовника — перевізнику (його черга); після перевізника — обом."""
    o = allocation.order
    number = allocation.contract_number or f"до замовлення №{o.number}"
    link = f"/cabinet/orders/{o.pk}/contract/{allocation.pk}"
    if side == "customer":
        notify(allocation.carrier, K.CONTRACT_SIGNED,
               f"Замовник {o.customer} підписав договір-заявку {number}. Ваша черга підписати.", link, exclude=actor)
    else:
        notify_companies([o.customer, allocation.carrier], K.CONTRACT_SIGNED,
                         f"Договір-заявку {number} підписано обома сторонами. Можна призначати машини на рейси.",
                         link, exclude=actor)


# --- Рейси ---------------------------------------------------------------------------------

def _loaded(trip) -> bool:
    """Машина виїхала із завантаження. До цього рейс цікавить відправника, після — одержувача (хвиля Д-1):
    відправнику після виїзду сповіщень не надсилаємо, одержувачу до завантаження — теж."""
    return trip.departed_loading_at is not None


def _shipper_until_loaded(trip):
    return [] if _loaded(trip) else [trip.order.shipper]


def _consignee_once_loaded(trip):
    return [trip.cur_consignee] if _loaded(trip) else []  # з урахуванням переадресації


def trip_assigned(trip, actor=None):
    """Перевізник призначив машину → замовнику й відправнику. Одержувачу — ні: склад вивантаження
    бачить машину лише після завантаження (вимога Сергія 28.12; якщо він же замовник — отримає як замовник)."""
    o = trip.order
    notify_companies([o.customer, o.shipper], K.TRIP_ASSIGNED,
                     f"Призначено рейс ТТН {trip.ttn_number} на {trip.date:%d.%m.%Y}: {trip.allocation.carrier}, "
                     f"тягач {trip.tractor.plate}, замовлення №{o.number}",
                     _trip_link(trip), exclude=actor)


STEP_TEXT = {
    "arrive_loading": "Машина {plate} (ТТН {ttn}) прибула на завантаження: {loading}",
    "load": "Завантажено: ТТН {ttn}, машина {plate}, {loaded} т. Виїжджає до «{unloading}»",
    "arrive_unloading": "Машина {plate} (ТТН {ttn}) прибула на вивантаження: {unloading}",
    "deliver": "Доставлено: ТТН {ttn}, вивантажено {unloaded} т. Одержувач підписує акт",
}


def trip_progress(trip, step: str, actor=None):
    """Прибула на завантаження → замовнику, відправнику (машина в нього на точці) й перевізнику;
    завантажено / прибула на вивантаження → замовнику, одержувачу (машина їде до нього) й перевізнику;
    доставлено → замовнику й перевізнику (далі — акт і оплата). Водій — не перевізник: логіст,
    диспетчер і власник перевізника мають знати про кожен крок (рішення Сергія 28.12)."""
    if step not in STEP_TEXT:
        return
    o = trip.order
    text = STEP_TEXT[step].format(
        plate=trip.tractor.plate, ttn=trip.ttn_number, loading=trip.cur_loading_point.name,
        unloading=trip.cur_unloading_point.name, loaded=num(trip.loaded_t or 0), unloaded=num(trip.unloaded_t or 0),
    )
    carrier = trip.allocation.carrier
    if step == "deliver":
        to = [o.customer, carrier]
    elif step == "arrive_loading":
        to = [o.customer, o.shipper, carrier]
    else:
        to = [o.customer, trip.cur_consignee, carrier]
    notify_companies(to, K.TRIP_PROGRESS, text, _trip_link(trip), exclude=actor)


def delay(trip, minutes: int, reason: str, actor=None):
    """Затримка від водія → перевізнику (логіст, диспетчер, власник вирішують, що робити), замовнику й
    складу, до якого машина зараз їде: до завантаження — відправнику, після — одержувачу. Рішення Сергія 28.12."""
    o = trip.order
    text = (f"Затримка +{minutes} хв у рейсі ТТН {trip.ttn_number} (машина {trip.tractor.plate}): {reason}")
    notify_companies([trip.allocation.carrier, o.customer, *_shipper_until_loaded(trip), *_consignee_once_loaded(trip)],
                     K.TRIP_PROGRESS, text, _trip_link(trip),
                     exclude=actor)


def incident(event, actor=None):
    """ДТП або поломка → перевізнику й замовнику, помітно. Інші проблеми (черга, відмова) — перевізнику."""
    trip = event.trip
    urgent = event.kind in event.URGENT_KINDS
    text = (f"{event.get_kind_display().lstrip('⚠ ')} у рейсі ТТН {trip.ttn_number} (машина {trip.tractor.plate}): "
            f"{event.note}")
    to = [trip.allocation.carrier, trip.order.customer] if urgent else [trip.allocation.carrier]
    notify_companies(to, K.INCIDENT, text, _trip_link(trip), exclude=actor, urgent=urgent)


def _trip_parties(trip, dispute=None):
    """Учасники рейсу для сповіщень про спір: відправник — до виїзду машини або якщо спір відкрив він;
    одержувач — після завантаження (раніше він рейсу не бачить)."""
    o = trip.order
    opened = dispute.opened_role if dispute is not None else None
    shipper = [o.shipper] if opened == "shipper" else _shipper_until_loaded(trip)
    return [o.customer, trip.allocation.carrier, *shipper, *_consignee_once_loaded(trip)]


def _date(value) -> str:
    from django.utils import timezone
    return timezone.localtime(value).strftime("%d.%m.%Y") if value else ""


def dispute_opened(dispute, actor=None):
    """Відкрито спір → учасникам рейсу (див. _trip_parties); другій стороні — строк відповіді. Суми в тексті немає:
    сповіщення бачать і посади без доступу до сум (диспетчер)."""
    trip = dispute.trip
    notify_companies(_trip_parties(trip, dispute), K.DISPUTE_OPENED,
                     f"Відкрито спір за рейсом ТТН {trip.ttn_number}: {dispute.get_reason_display().lower()} "
                     f"({dispute.opened_company}). Відповідає {dispute.respondent_company} — до "
                     f"{_date(dispute.response_due_at)}; без відповіді спір перейде до оператора. Рейс триває.",
                     _trip_link(trip), exclude=actor)


def dispute_changed(dispute, actor=None):
    """Відповідь сторони, передача оператору, прийняття чи заперечення рішення, закриття → усім
    учасникам рейсу."""
    trip = dispute.trip
    S = dispute.State
    head = f"Спір за рейсом ТТН {trip.ttn_number} ({dispute.get_reason_display().lower()})"
    if dispute.state == S.SETTLED:
        text, kind = f"{head} врегульовано: {dispute.responded_company} погодилася з вимогою.", K.DISPUTE_DECIDED
    elif dispute.state == S.ESCALATED:
        text, kind = f"{head} передано оператору платформи: {dispute.get_escalation_reason_display().lower()}.", \
            K.DISPUTE_OPENED
    elif dispute.state == S.OBJECTED:
        text, kind = (f"{head}: {dispute.objected_company} не прийняла рішення оператора. Спір на платформі "
                      "закрито; далі сторони вирішують самостійно."), K.DISPUTE_DECIDED
    elif dispute.state in (S.RESOLVED, S.REJECTED):
        verdict = "вимогу відхилено" if dispute.state == S.REJECTED else "вимогу задоволено"
        text, kind = f"{head} закрито — рішення оператора прийнято ({verdict}).", K.DISPUTE_DECIDED
    else:
        return
    notify_companies(_trip_parties(trip, dispute), kind, text, _trip_link(trip), exclude=actor)


def dispute_decided(dispute):
    """Рекомендаційне рішення оператора → усім учасникам рейсу; сторони договору можуть заперечити
    у строк (ПС-9)."""
    trip = dispute.trip
    verdict = "вимогу відхилено" if dispute.decision_rejects else "вимогу вирішено на користь заявника"
    notify_companies(_trip_parties(trip, dispute), K.DISPUTE_DECIDED,
                     f"Рішення оператора за спором (ТТН {trip.ttn_number}): {verdict}. Заперечити можна до "
                     f"{_date(dispute.acceptance_due_at)}, інакше рішення вважається прийнятим. {dispute.resolution}",
                     _trip_link(trip))


def incident_cleared(trip, actor=None):
    """Диспетчер зняв позначку «Інцидент» → замовнику й перевізнику (як і сповіщення про ДТП/поломку)."""
    notify_companies([trip.allocation.carrier, trip.order.customer], K.INCIDENT,
                     f"Рейс ТТН {trip.ttn_number} (машина {trip.tractor.plate}) продовжується: інцидент знято.",
                     _trip_link(trip), exclude=actor)


def site_report(report, actor=None):
    """Повідомлення складу (хвиля Д-1) → перевізнику й замовнику, вид сповіщення «Інцидент у рейсі».

    Скарга «машина не відповідає ТТН»: перевізник бачить суть, але не автора (рішення Сергія); замовник —
    з автором. Відмова в прийманні — термінова: замовник має вирішити, що далі (чекати, переадресувати,
    повернути). Оператор бачить усі повідомлення в адмінці."""
    trip = report.trip
    o, carrier = trip.order, trip.allocation.carrier
    reason = report.get_reason_display().lower()
    note = f" {report.note}" if report.note else ""
    head = f"рейс ТТН {trip.ttn_number}, машина {trip.tractor.plate}"
    if report.kind == "mismatch":
        where = "на завантаженні" if report.role == "shipper" else "на вивантаженні"
        notify(carrier, K.INCIDENT, f"Скарга {where}: машина не відповідає ТТН — {reason} ({head}).{note} "
               "Перевірте машину й водія; за потреби замініть.", _trip_link(trip), exclude=actor)
        notify(o.customer, K.INCIDENT, f"{report.company} ({report.get_role_display().lower()}) повідомляє: машина "
               f"не відповідає ТТН — {reason} ({head}).{note}", _trip_link(trip), exclude=actor)
    elif report.kind == "loading_delay":
        ready = timezone.localtime(report.ready_at).strftime("%d.%m %H:%M")
        notify_companies([carrier, o.customer], K.INCIDENT,
                         f"Затримка відвантаження на «{trip.cur_loading_point.name}»: {reason}, готовність — {ready} ({head}). "
                         f"Простій з цього часу — з вини відправника.{note}", _trip_link(trip), exclude=actor)
    else:
        notify_companies([carrier, o.customer], K.INCIDENT,
                         f"{report.company} відмовив у прийманні: {reason} ({head}).{note} Рейс не скасовано — "
                         "замовник і перевізник вирішують: чекати, переадресувати чи повернути.",
                         _trip_link(trip), exclude=actor, urgent=True)


def payment_reserved(trip, payment, freight, actor=None):
    """Замовник зарезервував оплату → перевізнику (сума фрахту; комісія замовника йому ні до чого)."""
    carrier = trip.allocation.carrier
    notify(carrier, K.PAYMENT_RESERVED,
           f"Замовник {trip.order.customer} зарезервував оплату рейсу ТТН {trip.ttn_number}: фрахт {freight} грн. "
           "Виплата — після підпису акта одержувачем.",
           "/cabinet/finance", users=roles.users_with(carrier, roles.MONEY), exclude=actor)


# --- Запити на зміну рейсу (ПС-21) ------------------------------------------------------------

def _money_split(company, kind: str, text_money: str, text_plain: str, link: str, actor=None):
    """Сума — лише посадам, що бачать суми (керівник, логіст, бухгалтер); решті — той самий текст без суми."""
    if text_money == text_plain:
        return notify(company, kind, text_plain, link, exclude=actor)
    money = roles.users_with(company, roles.MONEY)
    notify(company, kind, text_money, link, users=money, exclude=actor)
    money_ids = {u.pk for u in money}
    others = [u for u in roles.working(company).values_list("user", flat=True) if u not in money_ids]
    return notify(company, kind, text_plain, link, users=others, exclude=actor) if others else []


def _has_driver_link(driver) -> bool:
    from fleet.models import DriverAccess  # автопарк не залежить від сповіщень

    return DriverAccess.objects.filter(driver=driver, is_active=True).exists()


def _compensation(req) -> str:
    if req.compensation_amount:
        return (f" Компенсація холостої подачі: {num(req.compensation_percent)} % фрахту = "
                f"{num(req.compensation_amount)} грн.")
    return ""


def change_requested(req, actor=None):
    """Запит чекає відповіді → стороні, що має погодити (усім її працівникам), і колегам автора
    (керівник перевізника знає про кожну заміну)."""
    trip = req.trip
    o, carrier = trip.order, trip.allocation.carrier
    link = _trip_link(trip)
    deadline = f" Відповісти до {req.deadline:%d.%m %H:%M}." if req.deadline else ""
    if req.kind in req.ROUTE_KINDS:  # переадресація
        return route_requested(req, actor)
    if req.kind == req.Kind.CANCEL:
        head = (f"Запит замовника {o.customer} скасувати рейс ТТН {trip.ttn_number} ({trip.date:%d.%m.%Y}, "
                f"тягач {trip.tractor.plate}). Причина: {req.reason}.")
        tail = f"{deadline} Без відповіді скасування набуде чинності."
        _money_split(carrier, K.CHANGE_REQUESTED, head + _compensation(req) + tail, head + tail, link, actor)
        notify(o.customer, K.CHANGE_REQUESTED, head + deadline, link, exclude=actor)
        return
    # Головне — на початку: текст сповіщення обрізається до 300 знаків
    text = (f"заміна в рейсі ТТН {trip.ttn_number} від {carrier}, тип кузова інший, ніж у замовленні.{deadline} "
            f"Причина: {req.reason}. {req.summary()}")
    notify(o.customer, K.CHANGE_REQUESTED, f"Потрібна ваша згода: {text}", link, exclude=actor)
    notify(carrier, K.CHANGE_REQUESTED, f"Чекає згоди замовника: {text}", link, exclude=actor)


def change_applied(req, actor=None):
    """Зміну виконано в рейсі → усім учасникам рейсу, яких вона стосується."""
    trip = req.trip
    o, carrier = trip.order, trip.allocation.carrier
    link = _trip_link(trip)
    if req.kind in req.ROUTE_KINDS:  # переадресація
        return route_applied(req, actor)
    if req.kind == req.Kind.CANCEL:
        text = f"Рейс ТТН {trip.ttn_number} ({trip.date:%d.%m.%Y}) скасовано замовником {o.customer}: {req.reason}."
        _money_split(carrier, K.CHANGE_DECIDED, text + _compensation(req), text, link, actor)
        if o.customer_id != carrier.pk:
            _money_split(o.customer, K.CHANGE_DECIDED, text + _compensation(req), text, link, actor)
        # Відправник і одержувач — щоб не чекали машину; суми їм ні до чого
        parties = [c for c in (o.shipper, o.consignee) if c is not None and c.pk not in {o.customer_id, carrier.pk}]
        notify_companies(parties, K.CHANGE_DECIDED, text, link, exclude=actor)
        return
    mark = " (після завантаження — відмітка до ТТН)" if req.after_loading else ""
    text = f"Заміна в рейсі ТТН {trip.ttn_number}{mark}. Причина: {req.reason}. {req.summary()}"
    to = [o.customer, carrier, trip.cur_consignee] + ([] if req.after_loading else [o.shipper])
    notify_companies(to, K.CHANGE_DECIDED, text, link, exclude=actor)
    driver = req.new_driver
    if driver is not None and req.old_driver_id != driver.pk and not _has_driver_link(driver):
        notify(carrier, K.CHANGE_DECIDED,
               f"У водія {driver.full_name} немає діючого посилання на сторінку водія: надішліть його в "
               f"«Автопарку», щоб він бачив рейс ТТН {trip.ttn_number}.", "/cabinet/fleet")


def change_decided(req, actor=None):
    """Запит відхилено, відкликано або протерміновано → автору й стороні, що мала погодити."""
    trip = req.trip
    o, carrier = trip.order, trip.allocation.carrier
    verdict = {req.State.REJECTED: "відхилено", req.State.WITHDRAWN: "відкликано",
               req.State.EXPIRED: "протерміновано (немає відповіді)"}.get(req.state, req.get_state_display().lower())
    note = f": {req.decision_note}" if req.state == req.State.REJECTED and req.decision_note else ""
    text = f"Запит «{req.get_kind_display().lower()}» за рейсом ТТН {trip.ttn_number} {verdict}{note}."
    notify_companies([o.customer, carrier], K.CHANGE_DECIDED, text, _trip_link(trip), exclude=actor)


# --- Переадресація й переїзд (задача 2.6) ------------------------------------------------------
# Суми доплати — лише посадам, що бачать суми (_money_split); диспетчер бачить запит без сум.

def _deadline(req) -> str:
    from django.utils import timezone as tz
    return f" Відповісти до {tz.localtime(req.deadline):%d.%m %H:%M}." if req.deadline else ""


def _surcharge(req) -> str:
    from trips.redirect_services import surcharge_text
    return f" Доплата: {surcharge_text(req)}."


def route_requested(req, actor=None):
    """Замовник просить змінити маршрут → перевізнику (усім: диспетчер бачить без суми), колегам замовника."""
    trip = req.trip
    o, carrier = trip.order, trip.allocation.carrier
    # Головне — на початку: текст сповіщення обрізається до 300 знаків
    head = (f"{req.get_kind_display()} рейсу ТТН {trip.ttn_number} (тягач {trip.tractor.plate}) — запит замовника "
            f"{o.customer}.{_deadline(req)}")
    rest = (f" {req.summary()}. Причина: {req.reason}. Без відповіді запит протерміновується, машина їде за "
            "первинним маршрутом.")
    plain = " Є доплата — погоджує керівник або логіст." if req.has_surcharge else ""
    _money_split(carrier, K.CHANGE_REQUESTED, head + _surcharge(req) + rest, head + plain + rest,
                 _trip_link(trip), actor)
    if o.customer_id != carrier.pk:
        _money_split(o.customer, K.CHANGE_REQUESTED, head + _surcharge(req) + rest, head + rest,
                     _trip_link(trip), actor)


def change_countered(req, actor=None):
    """Перевізник запропонував свою доплату → замовнику (погоджує або відхиляє)."""
    trip = req.trip
    o, carrier = trip.order, trip.allocation.carrier
    head = f"{carrier} пропонує іншу доплату за «{req.get_kind_display().lower()}» рейсу ТТН {trip.ttn_number}."
    _money_split(o.customer, K.CHANGE_REQUESTED, head + _surcharge(req) + _deadline(req), head + _deadline(req),
                 _trip_link(trip), actor)
    _money_split(carrier, K.CHANGE_REQUESTED, head + _surcharge(req), head, _trip_link(trip), actor)


def route_applied(req, actor=None):
    """Маршрут змінено → замовнику й перевізнику; новому одержувачу «до вас їде машина», старому — «машина до
    вас не приїде» (без посилання: доступу до рейсу в нього більше немає); відправнику — якщо машина ще в нього."""
    trip = req.trip
    o, carrier = trip.order, trip.allocation.carrier
    link = _trip_link(trip)
    mark = " (відмітка до ТТН)" if req.after_loading else ""
    head = f"{req.get_kind_display()} рейсу ТТН {trip.ttn_number} погоджено{mark}."
    doc = f" Додаткова угода {req.addendum_number} — підпишіть у картці рейсу." if req.addendum_number else ""
    rest = f" {req.summary()}."
    for company in ([carrier] if o.customer_id == carrier.pk else [carrier, o.customer]):
        _money_split(company, K.CHANGE_DECIDED, head + _surcharge(req) + doc + rest, head + doc + rest, link, actor)
    point = req.new_point
    loaded = trip.departed_loading_at is not None
    sides = {o.customer_id, carrier.pk}
    if req.stage == "loading":
        if o.shipper_id not in sides:
            notify(o.shipper, K.CHANGE_DECIDED, f"Машина {trip.tractor.plate} (ТТН {trip.ttn_number}) їде на "
                   f"завантаження до іншої вашої точки: {point.name}, {point.address}.", link, exclude=actor)
        return
    new = req.new_consignee if req.new_consignee_id else trip.cur_consignee
    if loaded and new.pk not in sides:
        notify(new, K.CHANGE_DECIDED, f"До вас їде машина {trip.tractor.plate} (ТТН {trip.ttn_number}, "
               f"{o.cargo_name}, {num(trip.loaded_t or trip.planned_t)} т) — {point.name}, {point.address}.",
               link, exclude=actor)
    old = req.old_consignee
    if loaded and old is not None and old.pk not in sides | {new.pk}:
        notify(old, K.CHANGE_DECIDED, f"Машина {trip.tractor.plate} (ТТН {trip.ttn_number}) до вас не приїде: "
               f"замовник {o.customer} переадресував вантаж.", "", exclude=actor)
    if not loaded and o.shipper_id not in sides:
        notify(o.shipper, K.CHANGE_DECIDED, f"Рейс ТТН {trip.ttn_number} після завантаження поїде до іншої точки "
               f"розвантаження: {point.name}.", link, exclude=actor)


def addendum_signed(req, side: str, actor=None):
    """Підпис додаткової угоди → другій стороні (її черга) або обом (підписано)."""
    trip = req.trip
    o, carrier = trip.order, trip.allocation.carrier
    if req.addendum_signed:
        text = f"Додаткову угоду {req.addendum_number} до рейсу ТТН {trip.ttn_number} підписано обома сторонами."
        notify_companies([o.customer, carrier], K.CONTRACT_SIGNED, text, _trip_link(trip), exclude=actor)
        return
    other = carrier if side == "customer" else o.customer
    who = "Замовник" if side == "customer" else "Перевізник"
    notify(other, K.CONTRACT_SIGNED, f"{who} підписав додаткову угоду {req.addendum_number} до рейсу ТТН "
           f"{trip.ttn_number}. Ваша черга підписати.", _trip_link(trip), exclude=actor)


# --- Компанія ------------------------------------------------------------------------------

def accreditation_changed(company, old: int, new: int):
    """Рішення оператора щодо акредитації → працівникам компанії."""
    label = company.Accreditation(new).label
    if old == company.Accreditation.NONE and new != old:
        text = f"Компанію акредитовано ({label.lower()}). Тепер можна публікувати замовлення, подавати пропозиції й підписувати договори."
    elif new > old:
        text = f"Рівень акредитації підвищено: {label.lower()}."
    else:
        text = f"Рівень акредитації змінено оператором: {label.lower()}. Подробиці — у розділі «Компанія»."
    notify(company, K.ACCREDITATION, text, "/cabinet/company")


def requisites_changed(company, changed: list[str], actor=None):
    """Адміністратор змінив реквізити компанії → усім колегам (рішення 28.12.2026 після хвилі В-1).
    Нове значення IBAN у тексті не показуємо: хто має право, побачить його в розділі «Компанія»."""
    who = " ".join(p for p in (getattr(actor, "first_name", ""), getattr(actor, "last_name", "")) if p) \
        or getattr(actor, "email", "") or "Адміністратор"
    notify(company, K.REQUISITES_CHANGED,
           f"{who} змінив(ла) реквізити компанії: {', '.join(changed)}. Якщо це не погоджено — "
           "одразу зверніться до адміністратора компанії й оператора платформи.",
           "/cabinet/company", exclude=actor)


def review_replied(review, actor=None):
    """Перевізник відповів на відгук → замовнику, який його залишив (рішення 28.12.2026, хвиля Г-1)."""
    notify(review.customer, K.REVIEW_REPLIED,
           f"{review.carrier} відповів на ваш відгук за рейсом {review.trip.ttn_number}.",
           _trip_link(review.trip), exclude=actor)


def document_rejected(doc):
    notify(doc.company, K.DOCUMENT_REJECTED,
           f"Оператор відхилив документ «{doc.get_kind_display()}»: {doc.review_note}. Завантажте виправлений.",
           "/cabinet/company")
