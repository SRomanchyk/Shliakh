"""Мобільна сторінка водія (Д-1…Д-4) і запрошення водія з кабінету перевізника.

Водій не має облікового запису: він входить за особистим посиланням /d/<токен> — його видає диспетчер
або водій отримує сам на /driver за номером телефону й кодом з SMS (П-5).
Токен — єдиний ключ, тому сесія Django тут не потрібна. Водій бачить і змінює лише свої рейси.

Поганий зв'язок. Телефон складає дії водія в чергу й надсилає їх, коли з'являється мережа. Тому кожна дія
несе «client_id» (ідентифікатор, який телефон дав дії) і «at» (коли водій натиснув кнопку). Повторне
надсилання тієї самої дії нічого не змінює й відповідає як на успішну («duplicate»: true).
"""

import datetime
import os
import re

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts import throttle
from companies.models import Membership
from fleet import login as driver_login
from fleet.models import DriverAccess
from notifications import events as notify
from notifications.models import DriverNotice  # автопарк і водій: виклик черги прочитано після «Заїжджаю»
from tracking.models import Position
from tracking.services import estimate_eta, record_position
from trips import services as trip_services
from trips.models import Trip, TripEvent
from queues import services as queue_services  # черга (хвиля 2)
from trips.redirect_services import mark_driver_seen  # переадресація

from . import access
from .actions import parse_weight, validation_errors

ACTIVE = [Trip.Status.PLANNED, Trip.Status.LOADING, Trip.Status.IN_TRANSIT, Trip.Status.UNLOADING]
PHOTO_MAX_MB = 10

CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
# Годинник телефона може трохи поспішати — до 5 хв вважаємо «щойно».
CLOCK_SKEW = datetime.timedelta(minutes=5)
# Дію, що пролежала в телефоні понад 3 доби, не приймаємо: рейс за цей час уже мав змінитися.
MAX_ACTION_AGE = datetime.timedelta(hours=72)
STATUS_STEPS = {"arrive_loading", "load", "arrive_unloading", "deliver"}


def client_time(value, now=None) -> datetime.datetime:
    """Час дії з телефона: коли водій натиснув кнопку. Без часу — зараз."""
    now = now or timezone.now()
    if value in (None, ""):
        return now
    try:
        at = parse_datetime(str(value))
    except ValueError:
        at = None
    if at is None:
        raise ValidationError("Некоректний час дії.")
    if timezone.is_naive(at):
        at = timezone.make_aware(at)
    if at > now + CLOCK_SKEW:
        raise ValidationError("Час дії в майбутньому: перевірте дату й час на телефоні.")
    if at < now - MAX_ACTION_AGE:
        raise ValidationError("Дію записано на телефоні понад 3 доби тому — її не прийнято. Повідомте диспетчера.")
    return min(at, now)


def _client_id(data) -> str:
    cid = str(data.get("client_id") or "").strip()
    if cid and not CLIENT_ID_RE.match(cid):
        raise ValidationError("Некоректний ідентифікатор дії.")
    return cid


PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"}


def _check_photo(photo):
    if not (photo.content_type or "").startswith("image/"):
        raise ValidationError("Потрібне зображення (фото талону, пломби чи вантажу).")
    if photo.size > PHOTO_MAX_MB * 1024 * 1024:
        raise ValidationError(f"Фото більше {PHOTO_MAX_MB} МБ.")
    # Тип файлу телефон називає сам (content_type), а назву дає відвідувач. Файл «x.html» чи «x.svg» з
    # типом image/png інакше ліг би на диск із цим розширенням. Чуже розширення замінюємо на .jpg
    # (аудит безпеки): фото не відкидаємо, але й HTML/SVG під адресою платформи не з'явиться.
    base, ext = os.path.splitext(os.path.basename(photo.name or "photo"))
    if ext.lower() not in PHOTO_EXTENSIONS:
        photo.name = f"{base[:80] or 'photo'}.jpg"


def _dispatcher(acc: DriverAccess):
    """Кому дзвонить водій. Спершу — диспетчер перевізника з телефоном (бажано той, хто надіслав водієві
    посилання: він і веде цього водія), інакше — загальний телефон компанії."""
    carrier = acc.driver.carrier
    staff = (Membership.objects.filter(company=carrier, position=Membership.Position.DISPATCHER, is_active=True,
                                       user__is_active=True)
             .exclude(user__phone="").select_related("user"))
    m = (staff.filter(user_id=acc.created_by_id).first() if acc.created_by_id else None) or staff.order_by("id").first()
    if m:
        name = " ".join(p for p in (m.user.first_name, m.user.last_name) if p) or "Диспетчер"
        return {"name": name, "phone": m.user.phone}
    if carrier.phone:
        return {"name": str(carrier), "phone": carrier.phone}
    return None


def _access(token: str, request=None) -> DriverAccess:
    # Захист від перебору посилань: до 20 недійсних з однієї IP за 15 хв, далі 429.
    ip = throttle.by_ip(request) if request is not None else None
    if ip:
        throttle.ensure_allowed((throttle.DRIVER_TOKEN_IP, ip))
    acc = DriverAccess.find(token)
    if acc is None:
        if ip:
            throttle.DRIVER_TOKEN_IP.fail(ip)
        raise Http404("Посилання недійсне або відкликане. Попросіть диспетчера надіслати нове.")
    acc.touch()
    return acc


def _point(p, side, order_note=""):
    f = queue_services.flow(p, side)  # два потоки черги: години й запис — потоку, до якого їде водій
    return {
        "name": p.name, "address": p.address, "lat": p.lat, "lng": p.lng, "hours": f.hours,
        "entrance_note": p.entrance_note, "contact_name": p.contact_name, "contact_phone": p.contact_phone,
        "queue_required": f.queue_required and f.queue_mode == "slots",
        "order_note": order_note,  # примітка до точки саме в цьому замовленні (Д-1)
    }


def _trip(t: Trip) -> dict:
    o = t.order
    eta = estimate_eta(t) if t.status == Trip.Status.IN_TRANSIT else t.eta_unloading_at
    if t.incident_since is not None:
        eta = None  # інцидент (ДТП, поломка): час прибуття не рахується, доки диспетчер не зніме позначку
    return {
        "id": t.id, "ttn_number": t.ttn_number, "date": t.date, "status": t.status,
        "status_display": t.get_status_display(), "cargo": o.cargo_name, "planned_t": t.planned_t,
        "loading_hours": o.loading_hours,  # години вікна завантаження (хвиля 4)
        "loaded_t": t.loaded_t, "unloaded_t": t.unloaded_t, "tractor": t.tractor.plate,
        "trailer": t.trailer.plate if t.trailer else None, "from": _point(t.cur_loading_point, "loading", t.cur_loading_note),
        "to": _point(t.cur_unloading_point, "unloading", t.cur_unloading_note), "eta": eta, "distance_km": o.distance_km,
        "customer": str(o.customer), "consignee": str(t.cur_consignee),
        "signed_driver_at": t.signed_driver_at, "ttn_fixed": t.ttn_data is not None,
        "incident_since": t.incident_since,
        # черга (хвиля 2): слот, № у черзі, очікування, виклик «заїжджайте» — видно й без push
        "queue": queue_services.driver_queue(t),
        # Заміни екіпажу в рейсі (запити на зміну, хвиля Д-1): новий водій бачить, що змінилося
        "crew_changes": [
            # лише нові значення: дані попереднього водія (посвідчення) новому не показуємо
            {"at": r.applied_at, "text": "; ".join(f"{c['label']}: {c['new']}" for c in r.changes),
             "reason": r.reason}
            for r in t.change_requests.filter(kind="crew", applied_at__isnull=False).order_by("applied_at")
        ],
        # переадресація й переїзд: водій бачить нову точку й причину (без сум — це справа перевізника)
        "route_changes": [
            {"at": r.applied_at, "kind": r.kind, "kind_display": r.get_kind_display(), "stage": r.stage,
             "text": "; ".join(f"{c['label']}: {c['new']}" for c in r.changes), "reason": r.reason}
            for r in t.change_requests.filter(kind__in=["redirect", "relocate"], applied_at__isnull=False)
            .order_by("applied_at")
        ],
    }


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_home(request, token):
    """Д-1. Мої рейси: поточні й заплановані, плюс кілька останніх виконаних."""
    acc = _access(token, request)
    qs = Trip.objects.filter(driver=acc.driver).select_related(
        "allocation__order__loading_point", "allocation__order__unloading_point",
        "allocation__order__customer", "allocation__order__consignee", "tractor", "trailer",
        "loading_point_override", "unloading_point_override", "consignee_override",
    )
    current = qs.filter(status__in=ACTIVE).order_by("date", "seq")
    recent = qs.filter(status=Trip.Status.DELIVERED).order_by("-delivered_at")[:5]
    mark_driver_seen(current)  # переадресація: диспетчер бачить, що водій відкрив новий маршрут
    d = acc.driver
    return Response({
        "driver": {"name": d.full_name, "carrier": str(d.carrier), "carrier_phone": d.carrier.phone},
        "dispatcher": _dispatcher(acc),
        "trips": [_trip(t) for t in current],
        "recent": [_trip(t) for t in recent],
    })


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@parser_classes([JSONParser, MultiPartParser])
@validation_errors
def driver_step(request, token, pk, step):
    """Д-2…Д-4. Кнопки водія. Перехід між статусами перевіряють функції trips/services.py.

    Стійка до повтору: дія з тим самим client_id виконується лише раз (див. опис модуля).
    """
    acc = _access(token, request)
    trip = get_object_or_404(Trip.objects.filter(driver=acc.driver), pk=pk)
    data = request.data
    known = STATUS_STEPS | {"sign", "delay", "incident", "position", "photo"} | {"queue_enter"}  # черга
    if step not in known:
        return Response({"detail": "Невідома дія."}, status=status.HTTP_404_NOT_FOUND)

    cid = _client_id(data)
    if cid and step != "position" and trip.events.filter(client_id=cid).exists():
        return _duplicate(trip)
    at = client_time(data.get("at"))

    try:
        with transaction.atomic():
            result = _do_step(trip, step, data, request.FILES, at, cid)
    except IntegrityError:
        # Дві копії однієї дії прийшли одночасно: першу записано, друга — повтор
        if cid and trip.events.filter(client_id=cid).exists():
            trip.refresh_from_db()
            return _duplicate(trip)
        raise
    if result is not None:
        return result
    trip.refresh_from_db()
    return Response(_trip(trip))


def _duplicate(trip: Trip):
    return Response({**_trip(trip), "duplicate": True})


def _not_before_last_status(trip: Trip, at):
    """Крок рейсу не може бути раніше за попередній (годинник телефона могли перевести)."""
    last = trip.events.filter(kind=TripEvent.Kind.STATUS).aggregate(m=Max("at"))["m"]
    return max(at, last) if last else at


def _flag(data, key) -> bool:
    """Позначка з форми чи JSON: true/1/on/так (ПС-17: «повітряна тривога»)."""
    return str(data.get(key) or "").strip().lower() in ("1", "true", "on", "yes", "так")


def _do_step(trip: Trip, step: str, data, files, at, cid: str):
    if step in STATUS_STEPS:
        at = _not_before_last_status(trip, at)
        ticket = (data.get("ticket") or "").strip()[:30]
        if step == "arrive_loading":
            trip_services.arrive_loading(trip, at=at)
        elif step == "load":
            trip_services.load(trip, parse_weight(data.get("weight")), ticket, at=at)
        elif step == "arrive_unloading":
            trip_services.arrive_unloading(trip, at=at)
        else:
            trip_services.deliver(trip, parse_weight(data.get("weight")), ticket, at=at)
        if cid:
            event = trip.events.filter(kind=TripEvent.Kind.STATUS).order_by("-id").first()
            event.client_id = cid
            event.save(update_fields=["client_id"])
        if step in ("arrive_loading", "arrive_unloading"):
            # черга: координати телефона з «Я на місці» — перевірка відстані (далі 2 км — позначка, розрив 12)
            queue_services.set_location(trip, "loading" if step == "arrive_loading" else "unloading",
                                        data.get("lat"), data.get("lng"))
        notify.trip_progress(trip, step)
    elif step == "queue_enter":
        # черга: водій позначає «Заїжджаю» після виклику — «На обслуговуванні»
        side = queue_services.current_side(trip)
        visit = queue_services.visit_of(trip, side) if side else None
        if visit is None:
            raise ValidationError("Ви не в черзі на цій точці.")
        if visit.state != "serving":  # повтор із телефона без зв'язку — нічого не змінює
            queue_services.serve(visit, now=at, by_driver=True)
        # автопарк і водій: «Заїжджаю» — відповідь на виклик; сповіщення-виклик більше не дзвонить і на інших
        # пристроях чи після перезавантаження сторінки
        DriverNotice.objects.filter(driver_id=trip.driver_id, trip=trip, kind="queue_called",
                                    read_at__isnull=True).update(read_at=timezone.now())
    elif step == "sign":
        trip_services.sign_ttn(trip, "driver")  # Д-5: Дія.Підпис підключимо пізніше; лише з мережею
    elif step == "delay":
        try:
            minutes = int(data.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        if not 5 <= minutes <= 24 * 60:
            raise ValidationError("Затримка — від 5 хвилин до доби.")
        reason = (data.get("reason") or "").strip()[:200] or "Затримка"
        trip_services.report_delay(trip, minutes, reason, at=at, client_id=cid, air_alert=_flag(data, "air_alert"))
        notify.delay(trip, minutes, reason)
    elif step == "incident":
        photo = files.get("photo")
        if photo:
            _check_photo(photo)
        event = trip_services.report_incident(trip, str(data.get("kind") or ""), (data.get("note") or "")[:300],
                                              photo=photo, at=at, client_id=cid,
                                              air_alert=_flag(data, "air_alert"))
        notify.incident(event)
    elif step == "position":
        try:
            # Телефон дає 15+ знаків після коми; у базі — 6 (точність ~10 см)
            lat, lng = round(float(data.get("lat")), 6), round(float(data.get("lng")), 6)
            speed = data.get("speed_kmh")
            speed = round(float(speed)) if speed not in (None, "") else None
        except (TypeError, ValueError):
            raise ValidationError("Немає координат.")
        # GPS-точка з телефона має свій час; та сама точка вдруге — повтор
        if data.get("at") and Position.objects.filter(trip=trip, at=at).exists():
            return Response({"ok": True, "duplicate": True})
        record_position(trip, lat, lng, at=at, speed_kmh=speed, source=Position.Source.APP)
        return Response({"ok": True})
    elif step == "photo":
        photo = files.get("photo")
        if not photo:
            raise ValidationError("Оберіть фото.")
        _check_photo(photo)
        TripEvent.objects.create(
            trip=trip, kind=TripEvent.Kind.PHOTO, at=at, photo=photo,
            note=(data.get("note") or "Фото").strip()[:300], client_id=cid,
        )
    return None


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_logout(request, token):
    """Кнопка «Вийти»: посилання на цьому телефоні перестає діяти. Увійти знову — за кодом з SMS
    або за новим посиланням від диспетчера."""
    acc = _access(token, request)
    acc.is_active = False
    acc.save(update_fields=["is_active"])
    return Response({"ok": True})


# --- П-5. Вхід водія за номером телефону й кодом з SMS (fleet/login.py) ----------------------

# Кожен запит коду надсилає SMS (гроші й спам), тому рахуємо всі запити, а не лише невдалі.
DRIVER_SMS_PHONE = throttle.Limiter("driver-sms-phone", limit=3, window=60 * 60)  # 3 коди на номер за годину
DRIVER_SMS_IP = throttle.Limiter("driver-sms-ip", limit=10, window=60 * 60)       # 10 номерів з однієї IP за годину
DRIVER_CODE_IP = throttle.Limiter("driver-code-ip", limit=20)                     # 20 неправильних кодів з IP за 15 хв

SENT_TEXT = ("Якщо номер є в автопарку перевізника, на нього надіслано SMS з кодом. "
             "Код діє {minutes} хв. Не прийшло — перевірте номер або зверніться до диспетчера.")
BAD_PHONE = "Вкажіть номер мобільного у форматі +380 XX XXX XX XX."


def _by_phone(phone: str) -> tuple[str, str]:
    return ("phone", phone)


def _sms_off():
    """SMS не підключено (заглушка): коду не буде, тож і запит не приймаємо — пояснюємо, що робити.
    403, а не 503: це не збій сервера (503 падав би в журнал помилок і листом адміністраторам)."""
    return Response({"detail": driver_login.SMS_OFF_TEXT, "sms": False}, status=status.HTTP_403_FORBIDDEN)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_login_status(request):
    """Що показати на /driver: форму входу за номером (sms: true) чи пораду попросити посилання."""
    enabled = driver_login.sms_login_enabled()
    return Response({"sms": enabled, "detail": None if enabled else driver_login.SMS_OFF_TEXT})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_login_request(request):
    """Крок 1: номер телефону → SMS з кодом. Відповідь однакова, чи є номер у базі, чи ні."""
    if not driver_login.sms_login_enabled():
        return _sms_off()
    phone = driver_login.normalize_phone(request.data.get("phone"))
    if phone is None:
        return Response({"phone": [BAD_PHONE]}, status=status.HTTP_400_BAD_REQUEST)
    ip = throttle.by_ip(request)
    throttle.ensure_allowed((DRIVER_SMS_IP, ip), (DRIVER_SMS_PHONE, _by_phone(phone)),
                            what="Забагато запитів коду.")
    DRIVER_SMS_IP.fail(ip)
    DRIVER_SMS_PHONE.fail(_by_phone(phone))
    driver_login.request_code(phone)
    return Response({"phone": phone, "detail": SENT_TEXT.format(minutes=driver_login.code_minutes())})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def driver_login_verify(request):
    """Крок 2: номер і код → особисте посилання водія /d/<токен>."""
    if not driver_login.sms_login_enabled():
        return _sms_off()
    phone = driver_login.normalize_phone(request.data.get("phone"))
    if phone is None:
        return Response({"phone": [BAD_PHONE]}, status=status.HTTP_400_BAD_REQUEST)
    ip = throttle.by_ip(request)
    throttle.ensure_allowed((DRIVER_CODE_IP, ip))
    try:
        result = driver_login.verify_code(phone, request.data.get("code"))
    except driver_login.LoginError as e:
        if e.wrong:
            DRIVER_CODE_IP.fail(ip)
        return Response({"code": [str(e)]}, status=status.HTTP_400_BAD_REQUEST)
    return Response({"path": f"/d/{result.token}", "driver": result.driver.full_name})


# --- Кабінет перевізника: запрошення водія (А-3) -------------------------------------------

def _own_driver(request, pk):
    driver = get_object_or_404(access.drivers(request.user), pk=pk)
    access.require(request.user, "trips")  # посилання водію — дія рейсу (companies/roles.py)
    return driver


@api_view(["POST"])
def invite_driver(request, pk):
    """Нове посилання для водія. Показується один раз; попереднє посилання перестає діяти."""
    driver = _own_driver(request, pk)
    if not driver.is_active:
        return Response({"detail": "Водій позначений як «не працює»."}, status=status.HTTP_400_BAD_REQUEST)
    token = DriverAccess.issue(driver, request.user)
    return Response({"path": f"/d/{token}", "driver": driver.full_name})


@api_view(["POST"])
def revoke_driver(request, pk):
    driver = _own_driver(request, pk)
    DriverAccess.objects.filter(driver=driver).update(is_active=False)
    return Response({"ok": True})

