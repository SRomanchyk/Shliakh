"""Події угоди → кому яке сповіщення (С-4). Викликається з шару API й сервісів компаній ПІСЛЯ успішної дії.

Тут лише тексти й адресати; бізнес-правила живуть у сервісах. actor — хто зробив дію: йому самому
сповіщення не надсилаємо (колегам із його компанії — так).
"""

from django.utils import timezone

from companies import roles
from orders.models import num

from . import driver as driver_push  # push водію (рішення 29.12.2026)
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


# --- власний транспорт (рішення 30.12.2026) ---

def offer_rejected_volume(offer, actor=None):
    """Замовник забрав решту рейсів під власний транспорт → нові пропозиції відхилено, їхнім перевізникам."""
    o = offer.order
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


# --- Узгодження договору-заявки (хвиля 5). Тексти без сум: їх бачить і диспетчер. ---

def _contract_parties(allocation, rev):
    """(компанія автора пропозиції, інша сторона)."""
    customer, carrier = allocation.order.customer, allocation.carrier
    return (customer, carrier) if rev.company_id == customer.pk else (carrier, customer)


def contract_proposed(rev, changed: list[str], actor=None, counter: bool = False):
    """Нова редакція договору → другій стороні: що змінено і що робити."""
    a = rev.allocation
    author, other = _contract_parties(a, rev)
    number = a.contract_number or f"до замовлення №{a.order.number}"
    what = ", ".join(changed[:6]).lower() + ("…" if len(changed) > 6 else "")
    head = "запропонував свою редакцію" if counter else "пропонує змінити умови"
    notify(other, K.CONTRACT_PROPOSED,
           f"{author} {head} договору-заявки {number} (редакція {rev.number}): {what}. Погодьте, відхиліть "
           "чи запропонуйте свою редакцію — до того договір не підписують.",
           f"/cabinet/orders/{a.order_id}/contract/{a.pk}", exclude=actor)


def contract_decided(rev, decision: str, actor=None, signature_reset: bool = False):
    """Рішення щодо пропозиції: погоджено чи відхилено → автору; відкликано → другій стороні."""
    a = rev.allocation
    author, other = _contract_parties(a, rev)
    number = a.contract_number or f"до замовлення №{a.order.number}"
    link = f"/cabinet/orders/{a.order_id}/contract/{a.pk}"
    if decision == "withdrawn":
        notify(other, K.CONTRACT_DECIDED,
               f"{author} відкликав пропозицію змін договору-заявки {number} (редакція {rev.number}).",
               link, exclude=actor)
        return
    if decision == "accepted":
        text = (f"{other} погодив редакцію {rev.number} договору-заявки {number}: це тепер чинні умови."
                + (" Підпис замовника скинуто — договір треба підписати знову." if signature_reset else ""))
        notify_companies([author, other] if signature_reset else [author], K.CONTRACT_DECIDED, text, link,
                         exclude=actor)
    else:
        notify(author, K.CONTRACT_DECIDED,
               f"{other} відхилив редакцію {rev.number} договору-заявки {number}. Причина: {rev.decision_comment}",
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
    driver_push.trip_assigned(trip)  # push водію: новий рейс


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
    from queues.services import progress_note  # черга (хвиля 2): № у черзі, «далеко від точки», слот і ETA
    text += progress_note(trip, step)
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
    operator_alert("dispute", f"Відкрито спір за рейсом ТТН {trip.ttn_number}: {dispute.get_reason_display().lower()} "
                   f"({dispute.opened_company} → {dispute.respondent_company}).", dispute)  # черга оператора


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
        operator_alert("dispute", f"{head} чекає рішення оператора.", dispute, urgent=True)  # черга оператора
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
    driver_push.incident_cleared(trip)  # push водію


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
        operator_alert("site_report", f"Скарга складу ({report.company}): машина не відповідає ТТН — {reason} "
                       f"({head}, перевізник {carrier}).{note}", report)  # документи ТЗ: черга оператора
        notify(o.customer, K.INCIDENT, f"{report.company} ({report.get_role_display().lower()}) повідомляє: машина "
               f"не відповідає ТТН — {reason} ({head}).{note}", _trip_link(trip), exclude=actor)
    elif report.kind == "loading_delay":
        ready = timezone.localtime(report.ready_at).strftime("%d.%m %H:%M")
        notify_companies([carrier, o.customer], K.INCIDENT,
                         f"Затримка відвантаження на «{trip.cur_loading_point.name}»: {reason}, готовність — {ready} ({head}). "
                         f"Простій з цього часу — з вини відправника.{note}", _trip_link(trip), exclude=actor)
        from . import driver as driver_notices  # автопарк і водій: нове вікно завантаження — водію
        driver_notices.loading_delayed(report)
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
        driver_push.trip_cancelled(trip, req.reason)  # push водію: рейс скасовано
        return
    driver_push.crew_changed(req)  # push водію: заміна водія чи машини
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
    _redirect_reserve_hint(trip)  # переадресація: доплата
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


# --- переадресація: доплата --------------------------------------------------------------------

def _redirect_reserve_hint(trip):
    """Оплату рейсу вже зарезервовано, а погоджена доплата — ні: замовнику (хто резервує) — нагадування."""
    from billing import services as billing  # сповіщення не залежать від розрахунків при завантаженні

    if billing.payment_of(trip) is None:
        return  # доплата зарезервується разом із фрахтом
    amount = billing.redirect_to_reserve(trip)
    if amount <= 0:
        return
    customer = trip.order.customer
    notify(customer, K.PAYMENT_RESERVED,
           f"Зарезервуйте доплату за зміну маршруту рейсу ТТН {trip.ttn_number}: {num(amount)} грн "
           "(доплата перевізнику й простій на попередній точці) — кнопка в «Фінансах».",
           "/cabinet/finance", users=roles.users_with(customer, roles.RESERVE))


def redirect_reserved(trip, amount, actor=None):
    """Замовник зарезервував доплату за зміну маршруту → перевізнику (хто бачить суми)."""
    carrier = trip.allocation.carrier
    notify(carrier, K.PAYMENT_RESERVED,
           f"Замовник {trip.order.customer} зарезервував доплату за зміну маршруту рейсу ТТН {trip.ttn_number}: "
           f"{num(amount)} грн. Виплата — разом із фрахтом.",
           "/cabinet/finance", users=roles.users_with(carrier, roles.MONEY), exclude=actor)


def route_proposed(proposal, actor=None):
    """Склад (одержувач чи відправник) пропонує замовнику змінити маршрут → замовнику; посилання відкриває
    форму «Змінити маршрут» із підставленими даними."""
    trip = proposal.trip
    customer = trip.order.customer
    what = proposal.get_kind_display().lower()
    who = f"{proposal.get_side_display().lower()} {proposal.company}"
    target = f"{proposal.new_point.name}" + (f", одержувач {proposal.new_consignee}" if proposal.new_consignee_id else "")
    notify(customer, K.CHANGE_REQUESTED,
           f"Рейс ТТН {trip.ttn_number}: {who} пропонує {what} — {target}. Причина: {proposal.reason}. "
           "Відкрийте, щоб надіслати запит перевізнику.",
           f"{_trip_link(trip)}?route_proposal={proposal.pk}", exclude=actor)


def route_proposal_answered(proposal, actor=None):
    """Замовник надіслав запит перевізнику за пропозицією складу або відхилив її → компанії-автору."""
    trip = proposal.trip
    if proposal.state == proposal.State.USED:
        text = (f"Замовник {trip.order.customer} надіслав перевізнику запит на зміну маршруту рейсу ТТН "
                f"{trip.ttn_number} за вашою пропозицією. Новий маршрут діятиме після погодження перевізником.")
    else:
        note = f": {proposal.answer_note}" if proposal.answer_note else ""
        text = f"Замовник {trip.order.customer} відхилив вашу пропозицію змінити маршрут рейсу ТТН {trip.ttn_number}{note}."
    notify(proposal.company, K.CHANGE_DECIDED, text, _trip_link(trip), exclude=actor)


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


# --- карта: координати й відгуки — відгук перевізника про замовника (хвиля 2) ---------------------

def customer_reviewed(review, actor=None):
    """Перевізник залишив відгук про замовника → замовнику (керівник і логісти, хто веде замовлення)."""
    notify(review.customer, K.CUSTOMER_REVIEW,
           f"Перевізник {review.carrier} залишив відгук про вашу компанію за рейсом {review.trip.ttn_number}: "
           f"{review.rating} з 5.", _trip_link(review.trip),
           users=roles.users_with(review.customer, roles.REVIEW), exclude=actor)


def customer_review_replied(review, actor=None):
    """Замовник відповів на відгук перевізника → перевізнику."""
    notify(review.carrier, K.REVIEW_REPLIED,
           f"{review.customer} відповів на ваш відгук за рейсом {review.trip.ttn_number}.",
           _trip_link(review.trip), exclude=actor)


def document_rejected(doc):
    notify(doc.company, K.DOCUMENT_REJECTED,
           f"Оператор відхилив документ «{doc.get_kind_display()}»: {doc.review_note}. Завантажте виправлений.",
           "/cabinet/company")


# --- Документи ТЗ (fleet/doc_checks.py): строки, скарги, рішення оператора; сповіщення оператору --------

FLEET_LINK = "/cabinet/fleet"


def _fleet_people(carrier):
    """Хто веде автопарк перевізника (посади з правом «автопарк»)."""
    return roles.users_with(carrier, roles.FLEET)


def _admin_link(obj) -> str:
    from django.urls import reverse
    return reverse(f"admin:{obj._meta.app_label}_{obj._meta.model_name}_change", args=[obj.pk])


def fleet_doc_expiring(carrier, what: str, valid_to, days_left: int):
    """Документ спливає за 30 / 7 днів або вже сплив (розрив 13) → тим, хто веде автопарк."""
    if days_left < 0:
        text = f"{what}: строк сплив {valid_to:%d.%m.%Y}. Завантажте чинний документ у «Автопарку»."
    else:
        text = f"{what}: строк спливає {valid_to:%d.%m.%Y} (через {days_left} дн.). Підготуйте новий документ."
    notify(carrier, K.FLEET_DOCS, text, FLEET_LINK, users=_fleet_people(carrier), urgent=days_left < 0)


def fleet_complaint_created(c, actor=None):
    """Скарга на документи → оператору (з автором) і перевізнику (суть без автора)."""
    from .services import notify_operator

    note = f" {c.note}" if c.note else ""
    notify(c.carrier, K.FLEET_DOCS, f"Скарга на документи: {c.subject_label} — {c.get_reason_display().lower()}."
           f"{note} Перевірте документи й дайте відповідь у «Автопарку». Рішення ухвалює оператор.",
           FLEET_LINK, users=_fleet_people(c.carrier))
    notify_operator("fleet_complaint", f"Скарга на документи ТЗ від {c.company} ({c.get_role_display().lower()}): "
                    f"{c.subject_label}, перевізник {c.carrier} — {c.get_reason_display().lower()}.{note}",
                    _admin_link(c))


def fleet_complaint_replied(c, actor=None):
    from .services import notify_operator
    notify_operator("fleet_reply", f"Перевізник {c.carrier} відповів на скаргу ({c.subject_label}): {c.carrier_reply}",
                    _admin_link(c))


def fleet_complaint_decided(c):
    """Рішення оператора → перевізнику й автору скарги (автор бачить лише свою скаргу)."""
    note = f" Коментар оператора: {c.decision_note}" if c.decision_note else ""
    notify(c.carrier, K.FLEET_DOCS, f"Рішення оператора за скаргою на документи ({c.subject_label}): "
           f"{c.get_state_display().lower()}.{note}", FLEET_LINK, users=_fleet_people(c.carrier),
           urgent=c.state == c.State.BLOCKED)
    link = f"/cabinet/trips/{c.trip_id}" if c.trip_id else ""
    notify(c.company, K.FLEET_DOCS, f"Оператор розглянув вашу скаргу на документи ({c.subject_label}): "
           f"{c.get_state_display().lower()}.{note}", link)


def fleet_flag_confirmed(flag):
    """Оператор підтвердив автоматичне зауваження → перевізнику (виправити документ)."""
    note = f" {flag.decision_note}" if flag.decision_note else ""
    notify(flag.carrier, K.FLEET_DOCS, f"Оператор підтвердив зауваження до документів ({flag.subject_label}): "
           f"{flag.carrier_text}{note}", FLEET_LINK, users=_fleet_people(flag.carrier))


def fleet_blocked(obj, blocked: bool):
    """ТЗ чи водія заблоковано / розблоковано оператором → перевізнику (усім: це впливає на рейси)."""
    noun = {"tractor": "Тягач", "trailer": "Причіп", "driver": "Водія"}[obj._meta.model_name]
    if blocked:
        text = (f"{noun} {obj} заблоковано оператором платформи: {obj.blocked_reason}. На нові рейси не "
                "призначається; рейси, що вже в дорозі, можна довезти. Виправте документи й зверніться до оператора.")
    else:
        text = f"{noun} {obj} розблоковано оператором платформи. Можна призначати на рейси."
    notify(obj.carrier, K.FLEET_DOCS, text, FLEET_LINK, urgent=blocked)


# --- автопарк і водій: продаж машини (рішення 29.12.2026, хвиля 2; fleet/transfer.py) ---------------

def fleet_archived(obj, new=None):
    """Оператор архівував тягач чи причіп (продано) → старому перевізнику; переданий запис → новому.
    Назву іншого перевізника жоден із них не бачить."""
    noun = {"tractor": "Тягач", "trailer": "Причіп"}[obj._meta.model_name]
    reason = f" Причина: {obj.archived_reason}." if obj.archived_reason else ""
    notify(obj.carrier, K.FLEET_DOCS, f"{noun} {obj.plate} архівовано оператором платформи (машину продано чи "
           f"передано).{reason} Історія рейсів лишається; на нові рейси запис не призначається.", FLEET_LINK,
           users=_fleet_people(obj.carrier))
    if new is not None:
        notify(new.carrier, K.FLEET_DOCS, f"Оператор платформи вніс у ваш автопарк {noun.lower()} {new.plate} "
               "(переданий від попереднього власника). Перевірте дані, внесіть свідоцтво про реєстрацію й "
               "документ права власності чи користування.", FLEET_LINK, users=_fleet_people(new.carrier))


def operator_alert(kind: str, text: str, obj=None, urgent: bool = False):
    """Сповіщення оператору про подію інших модулів (скарга складу, спір, документ компанії)."""
    from .services import notify_operator
    return notify_operator(kind, text, _admin_link(obj) if obj is not None else "", urgent=urgent)

# --- Карта замовлень: збережені пошуки перевізника (market/services.py) ----------------------

def _market_link(order=None) -> str:
    return f"/cabinet/market?order={order.pk}" if order is not None else "/cabinet/market"


def market_match(search, order, earlier: int = 0):
    """Нове замовлення під збережений пошук → лише власнику пошуку. Бюджет бачить і диспетчер
    (рішення 29.12.2026, хвиля 2): він подає пропозицію за ставкою."""
    o = order
    text = (f"Нове замовлення за пошуком «{search.name}»: №{o.number}, {o.cargo_name}, "
            f"{o.loading_point.name} → {o.unloading_point.name}, {o.date_from:%d.%m}–{o.date_to:%d.%m}")
    if o.budget_rate:
        text += f", бюджет {num(o.budget_rate)} {o.rate_suffix}"
    if earlier:
        text += f". Ще {earlier} нових за останню годину — у списку"
    notify(search.company, K.MARKET_MATCH, text, _market_link(o), users=[search.user])


def market_digest(search, count: int, still_open: int):
    """Зведення за годину: скільки нових замовлень за пошуком і скільки з пошуку відкрито зараз."""
    notify(search.company, K.MARKET_MATCH,
           f"За пошуком «{search.name}» за годину з'явилося нових замовлень: {count}. "
           f"Зараз відкрито за цим пошуком: {still_open}.",
           _market_link(), users=[search.user])

# --- Черга на точках (хвиля 2; docs/exception-processes.md, таблиця 1.6) --------------------------
# Вид сповіщення — «Перебіг рейсу» (окремого виду не додаємо, щоб не міняти choices і міграції).
# Водієві ці події йдуть окремо — queues/alerts.py (канал сповіщень водію). «Точка» — відправник для
# завантаження й одержувач для вивантаження (одержувач бачить машину лише після завантаження).

def _queue_head(visit) -> str:
    t = visit.trip
    return f"ТТН {t.ttn_number}, машина {t.tractor.plate}, {visit.point.name}"


def _queue_site(visit):
    o = visit.trip.order
    return o.shipper if visit.side == "loading" else o.consignee


def queue_slot(visit, text_slot: str, actor=None, moved: bool = False, by_point: bool = False):
    """Слот заброньовано → перевізнику й точці; перенесено → ще й замовнику (і перевізнику, якщо переніс склад)."""
    t = visit.trip
    if moved:
        who = "складом" if by_point else "перевізником"
        text = f"Слот {visit.get_side_display().lower()} перенесено {who}: {_queue_head(visit)} — {text_slot}"
        to = [t.allocation.carrier, _queue_site(visit), t.order.customer]
    else:
        text = f"Заброньовано слот {visit.get_side_display().lower()}: {_queue_head(visit)} — {text_slot}"
        to = [t.allocation.carrier, _queue_site(visit)]
    notify_companies(to, K.TRIP_PROGRESS, text, _trip_link(t), exclude=actor)


def queue_reminder(visit, text_slot: str):
    """За 2 год до слоту → перевізнику (диспетчер стежить, чи машина встигає)."""
    notify_companies([visit.trip.allocation.carrier], K.TRIP_PROGRESS,
                     f"Нагадування: слот {text_slot} — {_queue_head(visit)}", _trip_link(visit.trip))


def queue_late(visit, text_slot: str, eta: str):
    """За ETA машина не встигає на слот → перевізнику, точці, замовнику."""
    t = visit.trip
    notify_companies([t.allocation.carrier, _queue_site(visit), t.order.customer], K.TRIP_PROGRESS,
                     f"Машина запізнюється на слот {text_slot}: {_queue_head(visit)}, орієнтовне прибуття {eta}",
                     _trip_link(t))


def queue_called(visit, actor=None):
    """Виклик на заїзд → перевізнику (водієві — звуком на сторінці й через канал водія)."""
    note = f": {visit.call_note}" if visit.call_note else ""
    notify_companies([visit.trip.allocation.carrier], K.TRIP_PROGRESS,
                     f"Викликано на заїзд{note} — {_queue_head(visit)}", _trip_link(visit.trip), exclude=actor)


def queue_no_show(visit, text_slot: str):
    """Не з'явився → перевізнику, точці, замовнику."""
    t = visit.trip
    notify_companies([t.allocation.carrier, _queue_site(visit), t.order.customer], K.TRIP_PROGRESS,
                     f"Не з'явився на слот {text_slot}: {_queue_head(visit)}. Слот звільнено, "
                     "перевізнику потрібно забронювати новий.", _trip_link(t))


def queue_idle_started(visit):
    """Минув безкоштовний час на точці → перевізнику, точці, замовнику (години, без сум)."""
    t = visit.trip
    notify_companies([t.allocation.carrier, _queue_site(visit), t.order.customer], K.TRIP_PROGRESS,
                     f"Почався простій на {visit.get_side_display().lower()}: {_queue_head(visit)} — минув "
                     "безкоштовний час за договором.", _trip_link(t))


def queue_paused(point, visits, paused: bool, reason: str = "", actor=None, flow_title: str = "Приймання"):
    """Точка зупинила чи відновила потік черги (два потоки черги: «Приймання» / «Відвантаження») →
    перевізникам машин, що записані чи стоять у черзі цього потоку."""
    what = flow_title.lower()
    if paused:
        text = f"{point.name}: {what} зупинено — {reason}. Машини лишаються в черзі."
    else:
        text = f"{point.name}: {what} відновлено."
    carriers = {v.trip.allocation.carrier_id: v.trip.allocation.carrier for v in visits}
    notify_companies(list(carriers.values()), K.TRIP_PROGRESS, text, "/cabinet/trips", exclude=actor)

# --- Компенсації недовозів і пошкоджень (задача 2.7) -------------------------------------------
# Адресати — сторони договору (замовник і перевізник); сума — лише посадам, що бачать суми
# (керівник, логіст, бухгалтер), решті — той самий текст без суми. Вид — «Рішення за спором».

def _compensation_link(comp, doc: str) -> str:
    return f"/cabinet/trips/{comp.trip_id}/compensation/{comp.pk}/{doc}"


def _uah(value) -> str:
    return f"{num(value)} грн"


def compensation_claim(comp, actor=None):
    """Замовник сформував претензію → перевізнику: відповісти в спорі."""
    trip, dispute = comp.trip, comp.dispute
    head = f"Претензія № {comp.number} за рейсом ТТН {trip.ttn_number} ({comp.get_kind_display().lower()})"
    tail = (f" від {trip.order.customer}. Відповідайте в спорі до {_date(dispute.response_due_at)}: "
            "згодні — сформується акт врегулювання.")
    _money_split(trip.carrier, K.DISPUTE_OPENED, f"{head}: {_uah(comp.claimed_amount)}{tail}", f"{head}{tail}",
                 _compensation_link(comp, "claim"), actor)


def compensation_settlement(comp, actor=None):
    """Сформовано акт врегулювання (чи коригування простою) → обом сторонам договору: підписати."""
    trip = comp.trip
    label = "Коригування простою" if comp.kind == "idle" else "Акт врегулювання"
    head = f"{label} № {comp.number} за рейсом ТТН {trip.ttn_number}"
    tail = f". Підпишіть до {_date(comp.settlement_due_at)}."
    for company in (trip.order.customer, trip.carrier):
        _money_split(company, K.DISPUTE_DECIDED, f"{head}: {_uah(comp.amount)}{tail}", f"{head}{tail}",
                     _compensation_link(comp, "act"), actor)


def compensation_signed(comp, actor=None):
    """Акт підписано обома сторонами (або прийнято мовчанням) → бухгалтерам обох сторін."""
    trip = comp.trip
    head = f"Акт № {comp.number} за рейсом ТТН {trip.ttn_number} підписано"
    how = "коригування до рахунку на фрахт" if comp.kind == "idle" else comp.get_method_display().lower()
    money_text = f"{head}: {_uah(comp.amount)}, {how}."
    for company in (trip.order.customer, trip.carrier):
        _money_split(company, K.DISPUTE_DECIDED, money_text, f"{head}.", _compensation_link(comp, "act"), actor)


# --- Коригування рахунків (хвиля 6): billing/corrections.py ----------------------------------------------

def invoice_correction(corr, actor=None):
    """Сформовано коригування до рахунку → платнику (замовнику) і виставнику-перевізнику (для рахунку на фрахт).
    Суму й напрям бачать посади з доступом до сум; диспетчер — лише сам факт коригування."""
    trip = corr.trip
    head = (f"Коригування № {corr.number} до рахунку № {corr.doc_number} "
            f"({corr.doc_kind_display.lower()}) за рейсом ТТН {trip.ttn_number}: "
            f"{corr.get_reason_display().lower()}")
    word = "до доплати" if corr.difference > 0 else "до повернення замовнику"
    money_text = f"{head}; {word} {_uah(abs(corr.difference))}."
    link = f"/cabinet/trips/{trip.pk}/correction/{corr.pk}"
    companies = [corr.payer] + ([corr.issuer] if corr.issuer_id and corr.issuer_id != corr.payer_id else [])
    for company in companies:
        _money_split(company, K.INVOICE_CORRECTION, money_text, f"{head}.", link, actor)


# --- Посилання на замовлення: перевізник погодився за особистим посиланням (рішення 30.12.2026) ---------

def share_link_accepted(link, allocation, actor=None):
    """→ замовнику: хто погодився й на скільки рейсів; ставку — лише посадам, що бачать суми. Вид — той
    самий, що й «Пропозицію прийнято» (окремий вид означав би міграцію спільної таблиці)."""
    o = link.order
    head = (f"{allocation.carrier} погодився за особистим посиланням на замовлення №{o.number}: "
            f"{allocation.trips} рейс(ів)")
    tail = f"Договір-заявка {allocation.contract_number} чекає на ваш підпис."
    target = f"/cabinet/orders/{o.pk}/contract/{allocation.pk}"
    money = roles.users_with(o.customer, roles.MONEY)
    notify(o.customer, K.OFFER_ACCEPTED, f"{head} за ставкою {num(allocation.rate)} {o.rate_suffix}. {tail}",
           target, users=money, exclude=actor)
    others = [u for u in roles.working(o.customer).values_list("user", flat=True) if u not in {m.pk for m in money}]
    if others:
        notify(o.customer, K.OFFER_ACCEPTED, f"{head}. {tail}", target, users=others, exclude=actor)

# --- Хвиля 4 (погоджене): зміна вікна завантаження, відгук про перевізника -----------------------

def order_window_changed(order, change: dict, carriers, actor=None):
    """Замовник змінив вікно завантаження → перевізникам із договорами (логіст і диспетчер переплановують
    машини) і вантажовідправнику (чекати машини в інший час); водіям запланованих рейсів — на телефон.
    Звук водію — лише якщо змінилися години (рішення 29.12.2026, хвиля 2: звук — коли змінюється час)."""
    why = f" Причина: {change['reason']}." if change.get("reason") else ""
    text = (f"Замовник {order.customer} змінив вікно завантаження замовлення №{order.number} ({order.cargo_name}): "
            f"було {change['old']}, тепер {change['new']}.{why}")
    shipper = [order.shipper] if order.shipper_id != order.customer_id else []
    notify_companies(list(carriers) + shipper, K.ORDER_WINDOW, text, _order_link(order), exclude=actor)
    for trip in change.get("trips", []):
        hours = order.loading_hours or "у години роботи точки"
        driver_push.notify_driver(
            trip, "loading_window",
            f"Змінено вікно завантаження (ТТН {trip.ttn_number}, {trip.date:%d.%m}, "
            f"{trip.cur_loading_point.name}): {hours}.{why}",
            sound=change["hours_changed"])


def carrier_reviewed(review, actor=None, updated: bool = False):
    """Замовник залишив (чи змінив) відгук про перевізника → перевізнику (керівник і логісти — ті, хто веде
    відгуки; компанія з однієї людини — їй). Рішення 29.12.2026, хвиля 3."""
    what = "змінив відгук" if updated else "залишив відгук"
    notify(review.carrier, K.CARRIER_REVIEW,
           f"Замовник {review.customer} {what} про вашу компанію за рейсом {review.trip.ttn_number}: "
           f"{review.rating} з 5.", _trip_link(review.trip),
           users=roles.users_with(review.carrier, roles.REVIEW), exclude=actor)


# --- місячний акт платформи (billing/statements.py) ---------------------------------------------------

def platform_act_issued(act):
    """Акт послуг платформи за місяць сформовано → керівнику й бухгалтеру замовника (ті, хто резервує оплату
    й підписує фінансові документи; компанія з однієї людини — їй)."""
    from billing.statements import accept_days, period_title

    days = accept_days()
    silent = f" Якщо за {days} дн. не підписати й не заявити зауважень, акт вважається прийнятим." if days > 0 else ""
    due = (f" Рахунок за місяць № {act.invoice_number}: до сплати {act.due_total} грн (рейси без резерву)."
           if act.invoice_number else " Усе вже сплачено через резерви рейсів.")
    notify(act.customer, K.PLATFORM_ACT,
           f"Акт наданих послуг платформи № {act.number} за {period_title(act.period)}: {act.total} грн.{due}{silent}",
           f"/cabinet/finance/acts/{act.pk}", users=roles.users_with(act.customer, roles.RESERVE))


def platform_act_objected(act, actor=None):
    """Замовник заявив зауваження до акта → оператору платформи."""
    operator_alert("platform_act", f"Зауваження до акта послуг платформи № {act.number} ({act.customer}): "
                   f"{act.objection}", act)


# --- Рахунок і акт на фрахт з вибраних ТТН (billing/freight_bills.py) -------------------------------------
# Суми бачать посади з правом «суми» (керівник, логіст, бухгалтер); диспетчеру ці сповіщення ні до чого.

def _bill_link(bill) -> str:
    return f"/cabinet/finance/freight-bills/{bill.pk}"


def _bill_title(bill) -> str:
    return f"рахунок на фрахт № {bill.invoice_number} і акт № {bill.act_number}"


def freight_bill_issued(bill, actor=None):
    """Перевізник сформував рахунок і акт → замовнику (підписує керівник чи бухгалтер)."""
    count = bill.lines.count()
    notify(bill.customer, K.FREIGHT_BILL,
           f"{bill.carrier} виставив {_bill_title(bill)} від {bill.date:%d.%m.%Y}: {count} ТТН, "
           f"{_uah(bill.total)}. Перевірте й підпишіть акт або напишіть зауваження.",
           _bill_link(bill), users=roles.users_with(bill.customer, roles.MONEY), exclude=actor)


def freight_bill_signed(bill, actor=None):
    notify(bill.carrier, K.FREIGHT_BILL, f"{bill.customer} підписав акт № {bill.act_number} "
           f"(рахунок № {bill.invoice_number}, {_uah(bill.total)}).",
           _bill_link(bill), users=roles.users_with(bill.carrier, roles.MONEY), exclude=actor)


def freight_bill_objected(bill, actor=None):
    """Зауваження замовника → перевізнику: виправити (анулювати й сформувати заново) або пояснити."""
    notify(bill.carrier, K.FREIGHT_BILL, f"Зауваження {bill.customer} до акта № {bill.act_number}: "
           f"{bill.objection}"[:300], _bill_link(bill), users=roles.users_with(bill.carrier, roles.MONEY), exclude=actor)


def freight_bill_cancelled(bill, actor=None):
    reason = f": {bill.cancel_reason}" if bill.cancel_reason else ""
    notify(bill.customer, K.FREIGHT_BILL, f"{bill.carrier} анулював {_bill_title(bill)}{reason}"[:300],
           _bill_link(bill), users=roles.users_with(bill.customer, roles.MONEY), exclude=actor)
