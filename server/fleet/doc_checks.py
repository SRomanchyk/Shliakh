"""Перевірка документів ТЗ і водіїв (рішення 28.12.2026, «Документи на ТЗ»; розриви 11, 13, 17).

- Автоматичні перевірки без ШІ й без реєстрів МВС (`findings`): той самий VIN, держномер чи свідоцтво про
  реєстрацію в іншому записі (зокрема в іншого перевізника), формат VIN (контрольна цифра — лише
  попередження: у європейських VIN її часто немає), строк лізингу чи оренди, строк посвідчення водія
  й медичної довідки. Результат — позначки `FleetFlag` («потребує уваги оператора»).
- Запуск: при кожному збереженні тягача, причепа чи водія (сигнал нижче) і щодня (`run_all` — задача Celery
  `fleet.tasks.daily_doc_checks` і команда `manage.py check_fleet_docs`).
- Нагадування перевізнику: документ спливає за 30 і 7 днів, і коли вже сплив (`send_expiry_reminders`).
- Скарги «Повідомити про невідповідність» (`create_complaint`, `reply_complaint`) і рішення оператора
  (`decide_flag`, `decide_complaint`, `block`, `unblock`, `verify_docs`).
- Що бачать інші учасники (`public_status`): лише результат — «документи перевірено» чи «є зауваження»;
  скани бачать лише перевізник і оператор.
"""

import datetime
import re
from collections import defaultdict
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone

from .models import (
    Decision, DocReminder, Driver, FleetComplaint, FleetFlag, Ownership, Tractor, Trailer,
)

Code, Level = FleetFlag.Code, FleetFlag.Level

# Коди, які перевірка за даними не знімає: їх ставить ШІ за сканом (знімаються новим сканом чи оператором)
NOT_FROM_DATA = {Code.AI_REMARK}

KIND_NOUN = {Tractor: "тягач", Trailer: "причіп", Driver: "водій"}


def warn_days() -> int:
    """За скільки днів до кінця строку позначати «спливає»."""
    return int(getattr(settings, "FLEET_DOC_WARN_DAYS", 30))


def remind_days() -> list[int]:
    """За скільки днів нагадувати перевізнику (розрив 13): 30 і 7."""
    return sorted({int(d) for d in getattr(settings, "FLEET_DOC_REMIND_DAYS", [30, 7]) if int(d) > 0}, reverse=True)


# --- VIN ---------------------------------------------------------------------------------------------

VIN_RE = re.compile(r"[A-HJ-NPR-Z0-9]{17}")
_VIN_VALUES = {**{str(d): d for d in range(10)},
               **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9,
               **dict(zip("STUVWXYZ", range(2, 10)))}
_VIN_WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]


def vin_format_ok(vin: str) -> bool:
    return bool(VIN_RE.fullmatch((vin or "").upper()))


def vin_check_digit_ok(vin: str) -> bool:
    """Контрольна цифра (9-й символ) за ISO 3779 / північноамериканським правилом. Лише для попередження."""
    vin = (vin or "").upper()
    if not vin_format_ok(vin):
        return False
    total = sum(_VIN_VALUES[ch] * w for ch, w in zip(vin, _VIN_WEIGHTS))
    expected = "X" if total % 11 == 10 else str(total % 11)
    return vin[8] == expected


# --- Пошук дублів --------------------------------------------------------------------------------------

_CYR_TO_LAT = str.maketrans("АВЕІКМНОРСТХ", "ABEIKMHOPCTX")


def norm(value: str) -> str:
    """«САА 512734» і «caa512734» — той самий номер."""
    return re.sub(r"[\s\-./]", "", (value or "").upper()).translate(_CYR_TO_LAT)


@dataclass(frozen=True)
class Ref:
    model: type
    pk: int
    carrier_id: int
    carrier: str
    plate: str


class Index:
    """Держномери, свідоцтва й VIN усіх тягачів і причепів, і виведених з роботи теж: машина, яку старий
    власник лише вивів з роботи, а новий уже вносить, — саме той випадок, який треба побачити. Не враховуємо
    лише записи, архівовані оператором після продажу (fleet/transfer.py): їхні номери вільні."""

    def __init__(self):
        self.by = {"plate": defaultdict(list), "reg_cert": defaultdict(list), "vin": defaultdict(list)}
        for model in (Tractor, Trailer):
            rows = model.objects.filter(archived_at__isnull=True) \
                .values_list("pk", "carrier_id", "carrier__name", "plate", "reg_cert_number", "vin")
            for pk, carrier_id, carrier, plate, cert, vin in rows:
                ref = Ref(model, pk, carrier_id, carrier, plate)
                for key, value in (("plate", plate), ("reg_cert", cert), ("vin", vin)):
                    if norm(value):
                        self.by[key][norm(value)].append(ref)

    def others(self, key: str, value: str, obj) -> list[Ref]:
        return [r for r in self.by[key].get(norm(value), []) if not (r.model is type(obj) and r.pk == obj.pk)]


@dataclass(frozen=True)
class Finding:
    code: str
    level: str
    text: str          # для оператора: з назвою іншого перевізника
    carrier_text: str  # для перевізника: без чужих даних


DUP = {
    "plate": (Code.DUP_PLATE, "держномер", "plate"),
    "reg_cert": (Code.DUP_REG_CERT, "свідоцтво про реєстрацію", "reg_cert_number"),
    "vin": (Code.DUP_VIN, "VIN", "vin"),
}


def _duplicates(obj, index: Index) -> list[Finding]:
    out = []
    for key, (code, label, field) in DUP.items():
        value = getattr(obj, field, "")
        if not norm(value) or (key == "vin" and len(norm(value)) < 11):  # короткий заводський номер — не VIN
            continue
        refs = index.others(key, value, obj)
        if not refs:
            continue
        foreign = [r for r in refs if r.carrier_id != obj.carrier_id]
        where = "; ".join(f"{KIND_NOUN[r.model]} {r.plate} ({r.carrier})" for r in refs[:5])
        text = f"{label.capitalize()} {value} також указано: {where}."
        if foreign:
            carrier_text = (f"Такий самий {label} ({value}) указано в іншого перевізника на платформі. "
                            "Перевірте документ; оператор розгляне позначку.")
        else:
            carrier_text = (f"Такий самий {label} ({value}) указано у вашому записі "
                            f"{', '.join(r.plate for r in refs[:3])}. Виправте помилку.")
        out.append(Finding(code, Level.PROBLEM, text, carrier_text))
    return out


def _date(d: datetime.date) -> str:
    return d.strftime("%d.%m.%Y")


def _expiry(d, today, code_expired, code_expiring, what: str, expiring=True) -> list[Finding]:
    if d is None:
        return []
    if d < today:
        text = f"{what} сплив {_date(d)}."
        return [Finding(code_expired, Level.PROBLEM, text, f"{text} Завантажте чинний документ.")]
    if expiring and (d - today).days <= warn_days():
        text = f"{what} спливає {_date(d)} (через {(d - today).days} дн.)."
        return [Finding(code_expiring, Level.WARNING, text, f"{text} Підготуйте новий документ.")]
    return []


def findings(obj, today=None, index: Index | None = None) -> list[Finding]:
    """Що не так з документами запису. Виведені з роботи не перевіряємо."""
    today = today or timezone.localdate()
    if not obj.is_active:
        return []
    out: list[Finding] = []
    if isinstance(obj, Driver):
        out += _expiry(obj.license_valid_to, today, Code.LICENSE_EXPIRED, Code.LICENSE_EXPIRING,
                       "Строк посвідчення водія")
        out += _expiry(obj.medical_valid_to, today, Code.MEDICAL_EXPIRED, None, "Строк медичної довідки",
                       expiring=False)
        return out
    out += _duplicates(obj, index or Index())
    vin = (obj.vin or "").upper()
    # VIN тягача — завжди 17 символів; у причепа поле «VIN / заводський номер»: перевіряємо лише 17-значні
    if vin and (isinstance(obj, Tractor) or len(vin) == 17):
        if not vin_format_ok(vin):
            text = f"VIN {vin}: має бути 17 символів — латинські літери (крім I, O, Q) і цифри."
            out.append(Finding(Code.VIN_FORMAT, Level.PROBLEM, text, text + " Звірте зі свідоцтвом про реєстрацію."))
        elif not vin_check_digit_ok(vin):
            text = (f"VIN {vin}: контрольна цифра (9-й символ) не збігається. Для європейських VIN це звично — "
                    "лише попередження.")
            out.append(Finding(Code.VIN_CHECK_DIGIT, Level.INFO, text, "Звірте VIN зі свідоцтвом про реєстрацію."))
    if obj.ownership != Ownership.OWN:
        what = f"Строк договору ({obj.get_ownership_display().lower()})"
        if obj.ownership_valid_to is None:
            text = f"{obj.get_ownership_display()}: не вказано, до якої дати діє договір."
            out.append(Finding(Code.OWNERSHIP_NO_DATE, Level.WARNING, text, text + " Вкажіть «право діє до»."))
        out += _expiry(obj.ownership_valid_to, today, Code.OWNERSHIP_EXPIRED, Code.OWNERSHIP_EXPIRING, what)
    return out


# --- Позначки: синхронізація з результатом перевірки ----------------------------------------------------

def _subject_q(obj) -> Q:
    field = {Tractor: "tractor", Trailer: "trailer", Driver: "driver"}[type(obj)]
    return Q(**{field: obj})


def open_flags(obj):
    return FleetFlag.objects.filter(_subject_q(obj), resolved_at__isnull=True)


@transaction.atomic
def sync_flags(obj, found: list[Finding]) -> list[FleetFlag]:
    """Звести відкриті позначки запису з тим, що знайшла перевірка. Повертає нові позначки."""
    now = timezone.now()
    current = {f.code: f for f in open_flags(obj)}
    created = []
    for item in found:
        flag = current.pop(item.code, None)
        if flag is None:
            flag = FleetFlag(code=item.code, level=item.level, text=item.text, carrier_text=item.carrier_text)
            flag.set_subject(obj)
            flag.save()
            created.append(flag)
        elif (flag.level, flag.text, flag.carrier_text) != (item.level, item.text, item.carrier_text):
            flag.level, flag.text, flag.carrier_text = item.level, item.text, item.carrier_text
            flag.save(update_fields=["level", "text", "carrier_text", "checked_at"])
    gone = [f.pk for code, f in current.items() if code not in NOT_FROM_DATA]
    if gone:
        FleetFlag.objects.filter(pk__in=gone).update(resolved_at=now)
    return created


def check_object(obj, today=None, index: Index | None = None) -> list[FleetFlag]:
    return sync_flags(obj, findings(obj, today, index))


def _partners(obj, index: Index) -> list:
    """Записи, з якими obj має спільний номер: їм теж ставимо позначку одразу, а не наступного дня."""
    result = []
    for key, (_code, _label, field) in DUP.items():
        for r in index.others(key, getattr(obj, field, ""), obj):
            other = r.model.objects.filter(pk=r.pk).first()
            if other is not None:
                result.append(other)
    return result


@receiver(post_save, sender=Tractor)
@receiver(post_save, sender=Trailer)
@receiver(post_save, sender=Driver)
def _check_on_save(sender, instance, raw=False, update_fields=None, **kwargs):
    """Перевірка при збереженні. Службові збереження окремих полів (позначки оператора) — без перевірки."""
    if raw or (update_fields and not set(update_fields) & set(instance.doc_fields + ("is_active",))):
        return
    if isinstance(instance, Driver):
        check_object(instance)
        return
    index = Index()
    check_object(instance, index=index)
    for other in _partners(instance, index):
        check_object(other, index=index)


def run_all(today=None) -> dict:
    """Щоденна перевірка всього автопарку. Нові позначки «потребує уваги» — одним сповіщенням оператору."""
    from notifications.services import notify_operator

    today = today or timezone.localdate()
    index = Index()
    created = []
    count = 0
    for model in (Tractor, Trailer, Driver):
        for obj in model.objects.select_related("carrier").order_by("pk"):
            created += check_object(obj, today, index if model is not Driver else None)
            count += 1
    urgent = [f for f in created if f.level != Level.INFO]
    if urgent:
        notify_operator("fleet_flags", f"Щоденна перевірка документів ТЗ: нових зауважень — {len(urgent)} "
                        f"(напр. {urgent[0]}).", reverse("admin:fleet_attentionqueue_changelist"))
    reminders = send_expiry_reminders(today)
    return {"checked": count, "new_flags": len(created), "attention": len(urgent), "reminders": reminders}


# --- Нагадування перевізнику: документ спливає (розрив 13) ----------------------------------------------

def _expiring_docs(today):
    """(ключ, запис, назва документа, строк) для активних записів із датою строку."""
    horizon = today + datetime.timedelta(days=max(remind_days(), default=30))
    for model in (Tractor, Trailer):
        qs = model.objects.filter(is_active=True, ownership_valid_to__lte=horizon).exclude(ownership=Ownership.OWN)
        for v in qs.select_related("carrier"):
            noun = KIND_NOUN[model]
            yield (f"{model.__name__.lower()}:{v.pk}:ownership", v,
                   f"Договір ({v.get_ownership_display().lower()}) на {noun} {v.plate}", v.ownership_valid_to)
    for d in Driver.objects.filter(is_active=True).filter(
            Q(license_valid_to__lte=horizon) | Q(medical_valid_to__lte=horizon)).select_related("carrier"):
        if d.license_valid_to <= horizon:
            yield f"driver:{d.pk}:license", d, f"Посвідчення водія {d.full_name}", d.license_valid_to
        if d.medical_valid_to and d.medical_valid_to <= horizon:
            yield f"driver:{d.pk}:medical", d, f"Медична довідка водія {d.full_name}", d.medical_valid_to


def send_expiry_reminders(today=None) -> int:
    """Сповістити перевізника за 30 і 7 днів до кінця строку та в день, коли документ сплив. Кожне
    нагадування — один раз (DocReminder). Якщо перевірка пропустила поріг (сервер не працював), надсилається
    найближче нагадування, а пропущені більші пороги позначаються надісланими."""
    from notifications import events as notify

    today = today or timezone.localdate()
    thresholds = remind_days()
    sent = 0
    for key, obj, what, valid_to in _expiring_docs(today):
        left = (valid_to - today).days
        due = 0 if left < 0 else min((t for t in thresholds if left <= t), default=None)
        if due is None or DocReminder.objects.filter(key=key, valid_to=valid_to, days=due).exists():
            continue
        with transaction.atomic():
            for t in [due] + [t for t in thresholds if t > due]:
                DocReminder.objects.get_or_create(key=key, valid_to=valid_to, days=t)
            notify.fleet_doc_expiring(obj.carrier, what, valid_to, left)
        sent += 1
    return sent


# --- Що бачать учасники рейсу й перевізник --------------------------------------------------------------

def _remarks(obj) -> bool:
    """«Є зауваження»: відкрита проблема, яку оператор не відхилив, або підтверджена скарга, після якої
    оператор ще не перевірив документи заново."""
    if open_flags(obj).filter(level=Level.PROBLEM).exclude(decision=Decision.REJECTED).exists():
        return True
    confirmed = FleetComplaint.objects.filter(_subject_q(obj), state=FleetComplaint.State.CONFIRMED)
    if obj.docs_verified_at:
        confirmed = confirmed.filter(decided_at__gt=obj.docs_verified_at)
    return confirmed.exists()


def public_status(obj) -> dict | None:
    """Результат перевірки для замовника, відправника й одержувача — без сканів і без подробиць."""
    if obj is None:
        return None
    if obj.blocked_at:
        return {"status": "blocked", "label": "Заблоковано оператором платформи"}
    if _remarks(obj):
        return {"status": "remarks", "label": "Є зауваження до документів"}
    if obj.docs_verified_at:
        return {"status": "checked", "label": "Документи перевірено оператором"}
    return {"status": "not_checked", "label": "Документи ще не перевірено оператором"}


def carrier_review(obj) -> dict:
    """Для перевізника у «Автопарку»: результат і позначки, що потребують його дій (без чужих даних)."""
    data = public_status(obj)
    flags = open_flags(obj).exclude(decision=Decision.REJECTED).exclude(level=Level.INFO).order_by("created_at")
    data["flags"] = [{"code": f.code, "label": f.get_code_display(), "level": f.level, "text": f.carrier_text}
                     for f in flags]
    data["blocked_reason"] = obj.blocked_reason if obj.blocked_at else ""
    data["open_complaints"] = FleetComplaint.objects.filter(_subject_q(obj), state__in=FleetComplaint.ACTIVE).count()
    return data


# --- ШІ-перевірка сканів (заглушка — integrations/scan_ai.py) -------------------------------------------

SCAN_KINDS = {"reg_cert_scan": "reg_cert", "ownership_scan": "ownership", "license_scan": "license"}


def check_scans_ai(obj, fields) -> list[FleetFlag]:
    """Передати нові скани на ШІ-перевірку. ШІ лише позначає — рішення ухвалює оператор. Заглушка нічого
    не перевіряє й зовнішніх викликів не робить."""
    from integrations.base import IntegrationError
    from integrations.scan_ai import get_scan_checker

    checker = get_scan_checker()
    expected = {f: str(getattr(obj, f, "") or "") for f in obj.doc_fields if not f.endswith("_scan")}
    marks = []
    for field in fields:
        file = getattr(obj, field, None)
        if not file or field not in SCAN_KINDS:
            continue
        try:
            result = checker.check_scan(file, SCAN_KINDS[field], expected)
        except IntegrationError:
            continue
        if result.checked:
            marks += [m.message for m in result.marks]
    open_flags(obj).filter(code=Code.AI_REMARK).update(resolved_at=timezone.now())  # новий скан — нова перевірка
    if not marks:
        return []
    text = "ШІ позначив: " + "; ".join(marks)
    flag = FleetFlag(code=Code.AI_REMARK, level=Level.WARNING, text=text[:400],
                     carrier_text="Оператор перевіряє скан документа.")
    flag.set_subject(obj)
    flag.save()
    return [flag]


def scan_status_text() -> str:
    """Для адмінки: чи працює ШІ-перевірка (без зовнішніх викликів)."""
    from integrations.scan_ai import NOT_CHECKED, get_scan_checker

    try:
        name = get_scan_checker().name
    except Exception:  # noqa: BLE001 — не налаштовано справжній сервіс
        return "ШІ-перевірку не налаштовано."
    return NOT_CHECKED if name == "stub" else f"ШІ-перевірка: {name}."


def after_carrier_upload(obj, scans: list[str], user=None) -> None:
    """Перевізник завантажив скан: ШІ-позначки (поки заглушка) і сповіщення оператору «на перевірку»."""
    from notifications.services import notify_operator

    if not scans:
        return
    check_scans_ai(obj, scans)
    labels = ", ".join(str(obj._meta.get_field(f).verbose_name) for f in scans)
    notify_operator("fleet_docs", f"Нові документи на перевірку: {KIND_NOUN[type(obj)]} {obj} ({obj.carrier}) — "
                    f"{labels}.", reverse(f"admin:fleet_{type(obj).__name__.lower()}_change", args=[obj.pk]))


# --- Скарги «Повідомити про невідповідність» ------------------------------------------------------------

SUBJECTS = {"tractor": "tractor", "trailer": "trailer", "driver": "driver"}


def complaints_per_day() -> int:
    return int(getattr(settings, "FLEET_COMPLAINTS_PER_DAY", 10))


def create_complaint(trip, subject: str, role: str, company, reason: str, note: str, photo=None,
                     user=None) -> FleetComplaint:
    """Скарга від замовника, відправника чи одержувача рейсу. Правила проти зловживань: одна відкрита скарга
    компанії на той самий ТЗ, не більше FLEET_COMPLAINTS_PER_DAY скарг компанії на добу, «інше» — з описом."""
    from notifications import events as notify

    if subject not in SUBJECTS:
        raise ValidationError("Оберіть, чого стосується скарга: тягач, причіп чи водій.")
    obj = getattr(trip, SUBJECTS[subject])
    if obj is None:
        raise ValidationError("У рейсі немає такого запису.")
    if reason not in FleetComplaint.Reason.values:
        raise ValidationError({"reason": "Оберіть причину."})
    note = (note or "").strip()
    if reason == FleetComplaint.Reason.OTHER and len(note) < 5:
        raise ValidationError({"note": "Опишіть, що саме не так."})
    active = FleetComplaint.objects.filter(_subject_q(obj), company=company, state__in=FleetComplaint.ACTIVE)
    if active.exists():
        raise ValidationError("Ваша скарга на цей запис уже на розгляді оператора. Дочекайтеся рішення.")
    day_ago = timezone.now() - datetime.timedelta(days=1)
    if FleetComplaint.objects.filter(company=company, created_at__gte=day_ago).count() >= complaints_per_day():
        raise ValidationError("Забагато скарг за добу. Якщо справа термінова — зверніться до оператора платформи.")
    c = FleetComplaint(trip=trip, company=company, role=role, created_by=user, reason=reason, note=note[:2000])
    c.set_subject(obj)
    if photo:
        c.photo = photo
    with transaction.atomic():
        c.save()
        notify.fleet_complaint_created(c, user)
    return c


def reply_complaint(c: FleetComplaint, text: str, user) -> FleetComplaint:
    """Відповідь перевізника (що виправлено чи чому документи правильні). Рішення лишається за оператором."""
    from notifications import events as notify

    text = (text or "").strip()
    if len(text) < 5:
        raise ValidationError({"text": "Напишіть відповідь (що виправлено або чому документи правильні)."})
    if not c.is_active:
        raise ValidationError("Оператор уже ухвалив рішення за цією скаргою.")
    c.carrier_reply, c.replied_at, c.replied_by = text[:2000], timezone.now(), user
    c.state = FleetComplaint.State.ANSWERED
    with transaction.atomic():
        c.save(update_fields=["carrier_reply", "replied_at", "replied_by", "state"])
        notify.fleet_complaint_replied(c, user)
    return c


# --- Рішення оператора ----------------------------------------------------------------------------------

def _need_note(decision: str, note: str):
    if decision in (Decision.REJECTED, Decision.BLOCKED) and not (note or "").strip():
        raise ValidationError("Напишіть коментар: перевізник і автор скарги побачать підставу рішення.")


@transaction.atomic
def decide_flag(flag: FleetFlag, decision: str, note: str, user) -> FleetFlag:
    from audit.services import log
    from notifications import events as notify

    _need_note(decision, note)
    flag.decision, flag.decision_note = decision, (note or "").strip()[:300]
    flag.decided_at, flag.decided_by = timezone.now(), user
    flag.save(update_fields=["decision", "decision_note", "decided_at", "decided_by"])
    log(user, "fleet_flag_decided", flag.subject, f"Позначка «{flag.get_code_display()}»: "
        f"{flag.get_decision_display().lower()}. {flag.decision_note}", company=flag.carrier)
    if decision == Decision.BLOCKED:
        block(flag.subject, flag.decision_note, user)
    elif decision == Decision.CONFIRMED:
        notify.fleet_flag_confirmed(flag)
    return flag


@transaction.atomic
def decide_complaint(c: FleetComplaint, decision: str, note: str, user) -> FleetComplaint:
    from audit.services import log
    from notifications import events as notify

    if not c.is_active:
        raise ValidationError("За цією скаргою рішення вже ухвалено.")
    _need_note(decision, note)
    c.state = {Decision.CONFIRMED: c.State.CONFIRMED, Decision.REJECTED: c.State.REJECTED,
               Decision.BLOCKED: c.State.BLOCKED}[decision]
    c.decision_note, c.decided_at, c.decided_by = (note or "").strip()[:300], timezone.now(), user
    c.save(update_fields=["state", "decision_note", "decided_at", "decided_by"])
    log(user, "fleet_complaint_decided", c.subject, f"Скарга на документи ({c.get_reason_display().lower()}): "
        f"{c.get_state_display().lower()}. {c.decision_note}", company=c.carrier)
    if decision == Decision.BLOCKED:
        block(c.subject, c.decision_note, user)
    notify.fleet_complaint_decided(c)
    return c


@transaction.atomic
def block(obj, reason: str, user) -> None:
    """Заблокувати ТЗ чи водія: не призначається на нові рейси; рейси, що вже в дорозі, довозить."""
    from audit.services import log
    from notifications import events as notify

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Вкажіть причину блокування.")
    if obj.blocked_at:
        return
    obj.blocked_at, obj.blocked_reason = timezone.now(), reason[:300]
    obj.save(update_fields=["blocked_at", "blocked_reason"])
    log(user, "fleet_blocked", obj, f"Заблоковано оператором: {reason}", company=obj.carrier)
    notify.fleet_blocked(obj, True)


@transaction.atomic
def unblock(obj, user) -> None:
    from audit.services import log
    from notifications import events as notify

    if not obj.blocked_at:
        return
    was = obj.blocked_reason
    obj.blocked_at, obj.blocked_reason = None, ""
    obj.save(update_fields=["blocked_at", "blocked_reason"])
    log(user, "fleet_unblocked", obj, f"Розблоковано оператором (було: {was})", company=obj.carrier)
    notify.fleet_blocked(obj, False)


def verify_docs(obj, user) -> None:
    """Оператор звірив скани з даними: «документи перевірено» (до наступної зміни документа)."""
    from audit.services import log

    obj.docs_verified_at, obj.docs_verified_by = timezone.now(), user
    obj.save(update_fields=["docs_verified_at", "docs_verified_by"])
    log(user, "fleet_docs_verified", obj, "Документи перевірено оператором", company=obj.carrier)


def blocked_problem(obj) -> str | None:
    """Текст помилки для призначення на рейс, якщо запис заблоковано (trips.models.Trip.clean)."""
    if obj is not None and obj.blocked_at:
        return f"{KIND_NOUN[type(obj)].capitalize()} {obj} заблоковано оператором платформи: {obj.blocked_reason}"
    return None
