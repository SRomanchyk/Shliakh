"""Продаж машини: оператор архівує або передає тягач чи причіп (рішення 29.12.2026, хвиля 2, «Документи ТЗ»).

Держномер і VIN унікальні серед живих записів, тож новий власник не внесе машину, поки є запис старого.
Оператор (на звернення нового власника) в адмінці:
- **архівує** старий запис: він виводиться з роботи (прив'язки закриваються), історія рейсів лишається,
  номер і VIN звільняються — новий власник вносить машину сам зі свого кабінету;
- або **передає** машину: архівує старий запис і одразу створює новий у вказаного перевізника з тими самими
  номером, VIN і характеристиками, але без документів і без перевірки — їх вносить новий власник.

Автоперевірка дублів (fleet/doc_checks.py) архівовані записи не враховує, тож і далі ловить лише спроби двох
перевізників одночасно тримати ту саму машину.
"""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from .models import Ownership, Tractor, Trailer

# Що переходить у новий запис. Документи (скани, право власності) — ні: їх вносить новий власник.
COPY = {
    Tractor: ["make_model", "plate", "vin", "year", "reg_cert_number"],
    Trailer: ["make_model", "plate", "vin", "year", "reg_cert_number", "kind", "body", "capacity_t", "volume_m3"],
}


def busy_trips(obj):
    """Незавершені рейси машини: заплановані або в дорозі. Їх треба довезти чи переназначити до архівування."""
    from trips.models import Trip  # рейси — модуль поверх автопарку

    field = "tractor" if isinstance(obj, Tractor) else "trailer"
    return Trip.objects.filter(**{field: obj}, status__in=[Trip.Status.PLANNED, *Trip.ACTIVE]).order_by("date")


def _close_links(obj, today) -> list[str]:
    """Відкриті прив'язки закрити сьогоднішнім днем, майбутні — скасувати (як «вивести з роботи» в кабінеті)."""
    sets = [obj.driver_assignments.all(), obj.trailer_couplings.all()] if isinstance(obj, Tractor) \
        else [obj.couplings.all()]
    done = []
    for qs in sets:
        for link in qs.filter(models.Q(date_to__isnull=True) | models.Q(date_to__gt=today)):
            if link.date_from > today:
                done.append(f"скасовано майбутню {link}")
                link.delete()
            else:
                link.date_to = today
                link.save(update_fields=["date_to"])
                done.append(f"закрито {link}")
    return done


@transaction.atomic
def archive(obj, reason: str, user, *, new_carrier=None, now=None):
    """Архівувати тягач чи причіп; з new_carrier — ще й створити запис у нового власника. Повертає новий запис
    або None."""
    from audit.services import log
    from notifications import events as notify

    from . import doc_checks

    now = now or timezone.now()
    reason = " ".join((reason or "").split())[:300]
    if not isinstance(obj, (Tractor, Trailer)):
        raise ValidationError("Архівувати можна лише тягач чи причіп.")
    obj = type(obj).objects.select_for_update().get(pk=obj.pk)
    if obj.archived_at:
        raise ValidationError("Запис уже архівовано.")
    if not reason:
        raise ValidationError("Вкажіть причину (напр. «продано, договір купівлі-продажу № … від …»).")
    if new_carrier is not None:
        if not new_carrier.is_carrier:
            raise ValidationError(f"{new_carrier} не зареєстрована як перевізник.")
        if new_carrier.pk == obj.carrier_id:
            raise ValidationError("Новий власник — той самий перевізник. Передавати нічого не треба.")
    busy = [t.ttn_number for t in busy_trips(obj)]
    if busy:
        raise ValidationError(f"{obj} призначено на незавершені рейси (ТТН {', '.join(busy)}). Перевізник має "
                              "довезти їх або переназначити на іншу машину — тоді архівуйте.")

    links = _close_links(obj, timezone.localdate(now))
    obj.is_active = False
    obj.archived_at, obj.archived_by, obj.archived_reason = now, user, reason
    obj.save(update_fields=["is_active", "archived_at", "archived_by", "archived_reason"])
    noun = obj._meta.verbose_name
    log(user, "fleet_archived", obj, f"Архівовано оператором ({noun} {obj.plate}): {reason}"
        + (f" Прив'язки: {'; '.join(links)}." if links else ""), company=obj.carrier)

    new = None
    if new_carrier is not None:
        model = type(obj)
        new = model(carrier=new_carrier, ownership=Ownership.OWN, **{f: getattr(obj, f) for f in COPY[model]})
        new.full_clean()
        new.save()
        obj.transferred_to = new
        obj.save(update_fields=["transferred_to"])
        log(user, "created", new, f"Передано оператором від попереднього власника ({noun} {new.plate}): {reason}",
            company=new_carrier)

    # Позначки старого запису знімаються (виведений з роботи не перевіряється); записи, з якими він мав спільний
    # номер, перевіряються заново — дубль із проданою машиною зникає.
    index = doc_checks.Index()
    doc_checks.check_object(obj, index=index)
    for other in doc_checks._partners(obj, index):
        doc_checks.check_object(other, index=index)
    notify.fleet_archived(obj, new)
    return new
