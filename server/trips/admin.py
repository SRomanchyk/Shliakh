from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.timezone import localtime

from orders.models import num

from . import services
from .models import Dispute, SiteReport, Trip, TripEvent

TTN_ROWS = [
    ("Реквізити", lambda t: f"№ {t['number']} від {t['date'][8:10]}.{t['date'][5:7]}.{t['date'][:4]}"),
    ("Тягач", lambda t: t["vehicle"]["tractor"]),
    ("Причіп", lambda t: t["vehicle"]["trailer"]),
    ("Вид перевезень", lambda t: t["vehicle"]["transport_kind"]),
    ("Перевізник", lambda t: "{name}, код {code}, {address}".format(**t["carrier"])),
    ("Водій", lambda t: "{name}, посвідчення {license}".format(**t["driver"])),
    ("Замовник", lambda t: "{name}, код {code}, {address}".format(**t["customer"])),
    ("Вантажовідправник", lambda t: "{name}, код {code}, {address}".format(**t["shipper"])),
    ("Вантажоодержувач", lambda t: "{name}, код {code}, {address}".format(**t["consignee"])),
    ("Пункт навантаження", lambda t: t["loading_point"]),
    ("Пункт розвантаження", lambda t: t["unloading_point"]),
    ("Вантаж", lambda t: "{name}; {quantity} {unit}; ціна з ПДВ {price_per_t} грн/т; сума {sum} грн".format(**t["cargo"])),
    ("Пакування", lambda t: t["cargo"]["packaging"]),
    ("Супровідні документи", lambda t: t["cargo"]["accompanying_docs"]),
]


def run_action(modeladmin, request, queryset, func, done):
    ok = 0
    for trip in queryset:
        try:
            func(trip, request.user)
            ok += 1
        except ValidationError as e:
            modeladmin.message_user(request, f"{trip}: {' '.join(e.messages)}", messages.ERROR)
    if ok:
        modeladmin.message_user(request, f"{done}: {ok}", messages.SUCCESS)


class TripEventInline(admin.TabularInline):
    model = TripEvent
    extra = 0
    fields = ["at", "kind", "status", "note", "delay_min", "created_by"]
    readonly_fields = fields
    can_delete = False
    verbose_name_plural = "Журнал рейсу"

    def has_add_permission(self, request, obj=None):
        return False


class DisputeInline(admin.TabularInline):
    model = Dispute
    extra = 0
    fields = ["created_at", "reason", "opened_company", "state", "resolution"]
    readonly_fields = fields
    can_delete = False
    show_change_link = True
    verbose_name_plural = "Спори"

    def has_add_permission(self, request, obj=None):
        return False



@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ["ttn_number", "date", "order_link", "carrier_name", "tractor_plate", "trailer_plate",
                    "driver", "weights", "status"]
    list_filter = ["status", "allocation__carrier", "allocation__order__number"]
    search_fields = ["ttn_number", "tractor__plate", "trailer__plate", "driver__last_name"]
    date_hierarchy = "date"
    autocomplete_fields = ["allocation", "tractor", "trailer", "driver"]
    readonly_fields = ["ttn_number", "status", "ttn_view", "tracking_view", "arrived_loading_at", "departed_loading_at",
                       "arrived_unloading_at", "delivered_at"]
    inlines = [TripEventInline, DisputeInline]
    actions = ["act_arrive_loading", "act_load", "act_arrive_unloading", "act_deliver", "act_share"]
    fieldsets = [
        (None, {"fields": [("ttn_number", "status"), "allocation", "date"]}),
        ("Зчіпка й водій", {"fields": ["tractor", "trailer", "driver"]}),
        ("Вага", {"fields": [("planned_t", "loaded_t", "loading_ticket"), ("unloaded_t", "unloading_ticket")]}),
        ("Час", {"fields": [("arrived_loading_at", "departed_loading_at"), "eta_unloading_at",
                            ("arrived_unloading_at", "delivered_at")]}),
        ("Трекінг", {"fields": ["tracking_view"]}),
        ("ТТН", {"fields": ["ttn_view"]}),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "allocation__order", "allocation__carrier", "tractor", "trailer", "driver"
        )

    @admin.display(description="замовлення", ordering="allocation__order__number")
    def order_link(self, obj):
        return f"№{obj.order.number}"

    @admin.display(description="перевізник")
    def carrier_name(self, obj):
        return obj.carrier

    @admin.display(description="тягач")
    def tractor_plate(self, obj):
        return obj.tractor.plate

    @admin.display(description="причіп")
    def trailer_plate(self, obj):
        return obj.trailer.plate

    @admin.display(description="вага, т (план / завант. / вивант.)")
    def weights(self, obj):
        return " / ".join(num(x) if x is not None else "—" for x in (obj.planned_t, obj.loaded_t, obj.unloaded_t))

    @admin.display(description="поля ТТН")
    def ttn_view(self, obj):
        if not obj.pk:
            return "З'явиться після збереження рейсу"
        ttn = obj.ttn
        note = "зафіксовано при виїзді із завантаження" if obj.ttn_data else "чернетка: оновлюється з довідників до виїзду"
        rows = format_html_join("", "<tr><th style='width:190px'>{}</th><td>{}</td></tr>",
                                ((label, get(ttn)) for label, get in TTN_ROWS))
        return format_html("<p class='help'>{}</p><table style='width:100%'>{}</table>", note, rows)

    @admin.action(description="Прибув на завантаження")
    def act_arrive_loading(self, request, qs):
        run_action(self, request, qs, lambda t, u: services.arrive_loading(t, u), "Прибули")

    @admin.action(description="Завантажено (вага з поля «завантажено»)")
    def act_load(self, request, qs):
        run_action(self, request, qs, lambda t, u: services.load(t, t.loaded_t, t.loading_ticket, u), "Виїхали")

    @admin.action(description="Прибув на вивантаження")
    def act_arrive_unloading(self, request, qs):
        run_action(self, request, qs, lambda t, u: services.arrive_unloading(t, u), "Прибули")

    @admin.action(description="Створити посилання на трекінг для складу (П-6)")
    def act_share(self, request, qs):
        from tracking.services import share_link  # трекінг — окремий модуль поверх рейсів

        for trip in qs:
            link = request.build_absolute_uri(share_link(trip).path)
            self.message_user(request, format_html('{}: <a href="{}" target="_blank">{}</a>', trip, link, link))

    @admin.display(description="трекінг")
    def tracking_view(self, obj):
        from tracking.services import estimate_eta, last_position, remaining_km

        if not obj.pk:
            return "—"
        p = last_position(obj)
        link = getattr(obj, "share_link", None)
        parts = []
        if p:
            eta = estimate_eta(obj, p)
            parts.append(format_html("Остання точка {} · до розвантаження ≈{} км · ETA {}",
                                     localtime(p.at).strftime("%d.%m %H:%M"), remaining_km(obj),
                                     localtime(eta).strftime("%d.%m %H:%M") if eta else "—"))
        else:
            parts.append("GPS-точок ще немає")
        if link:
            parts.append(format_html('Посилання для складу: <a href="{}" target="_blank">{}</a>', link.path, link.path))
        return format_html_join(mark_safe("<br>"), "{}", ((x,) for x in parts))

    @admin.action(description="Вивантажено (вага з поля «вивантажено»)")
    def act_deliver(self, request, qs):
        run_action(self, request, qs, lambda t, u: services.deliver(t, t.unloaded_t, t.unloading_ticket, u), "Доставлено")


@admin.register(TripEvent)
class TripEventAdmin(admin.ModelAdmin):
    list_display = ["trip", "at", "kind", "status", "note", "delay_min"]
    list_filter = ["kind", "status"]
    search_fields = ["trip__ttn_number", "note"]
    autocomplete_fields = ["trip"]


# --- Спори (ОП-3) ----------------------------------------------------------------------------

class DisputeStateFilter(admin.SimpleListFilter):
    """Черга спорів: за замовчуванням — ті, що чекають рішення (відкриті й у розгляді)."""

    title = "стан"
    parameter_name = "state"

    def lookups(self, request, model_admin):
        return [("active", "Чекають рішення"), *Dispute.State.choices, ("all", "Усі")]

    def choices(self, changelist):
        value = self.value() or "active"
        for lookup, title in self.lookup_choices:
            yield {
                "selected": value == lookup,
                "query_string": changelist.get_query_string({self.parameter_name: lookup}),
                "display": title,
            }

    def queryset(self, request, queryset):
        value = self.value() or "active"
        if value == "active":
            return queryset.filter(state__in=Dispute.ACTIVE)
        if value in Dispute.State.values:
            return queryset.filter(state=value)
        return queryset


DECISIONS = [
    ("", "— не змінювати —"),
    ("review", "Взяти в розгляд"),
    ("resolved", "Вирішити (рейс повернеться в попередній статус)"),
    ("rejected", "Відхилити (рейс повернеться в попередній статус)"),
]


class DisputeForm(forms.ModelForm):
    decision = forms.ChoiceField(label="рішення", choices=DECISIONS, required=False)

    class Meta:
        model = Dispute
        fields = ["resolution"]

    def clean(self):
        data = super().clean()
        decision = data.get("decision")
        if decision in ("resolved", "rejected") and not (data.get("resolution") or "").strip():
            self.add_error("resolution", "Напишіть текст рішення: його побачать усі учасники рейсу.")
        if decision == "review" and self.instance.state != Dispute.State.OPEN:
            self.add_error("decision", "У розгляд можна взяти лише відкритий спір.")
        return data


def _dt(value):
    return localtime(value).strftime("%d.%m.%Y %H:%M") if value else "—"


@admin.register(Dispute)
class DisputeAdmin(admin.ModelAdmin):
    form = DisputeForm
    list_display = ["created_at", "trip", "reason", "opened_company", "opened_role", "state", "previous_status"]
    list_filter = [DisputeStateFilter, "reason"]
    search_fields = ["trip__ttn_number", "description", "opened_company__name"]
    list_select_related = ["trip", "opened_company"]
    info_fields = ["trip_link", "state", "reason", "description", "opened_company", "opened_role", "opened_by",
                   "created_at", "previous_status", "participants", "weights_view", "damage_view", "photos_view",
                   "signatures_view", "track_view", "events_view", "resolved_by", "resolved_at"]

    def has_add_permission(self, request):
        return False  # спір відкриває учасник рейсу з кабінету

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        if obj and not obj.is_active:
            return self.info_fields + ["resolution"]
        return self.info_fields

    def get_fieldsets(self, request, obj=None):
        decision = ["resolution"] if obj and not obj.is_active else ["decision", "resolution"]
        return [
            ("Спір", {"fields": ["trip_link", ("state", "reason"), "description",
                                 ("opened_company", "opened_role", "opened_by"), ("created_at", "previous_status")]}),
            ("Дані рейсу", {"fields": ["participants", "weights_view", "damage_view", "photos_view",
                                       "signatures_view", "track_view", "events_view"]}),
            ("Рішення оператора", {"fields": decision + ["resolved_by", "resolved_at"],
                                   "description": "Рішення бачать усі учасники рейсу. Розподіл грошей за "
                                                  "рішенням — пізніше; поки за спором резерв заморожено."}),
        ]

    def save_model(self, request, obj, form, change):
        decision = form.cleaned_data.get("decision")
        try:
            if decision == "review":
                services.take_dispute(obj, request.user)
                Dispute.objects.filter(pk=obj.pk).update(resolution=obj.resolution)
            elif decision in ("resolved", "rejected"):
                services.resolve_dispute(obj, obj.resolution, request.user, reject=decision == "rejected")
            else:
                super().save_model(request, obj, form, change)  # чернетка тексту рішення
        except ValidationError as e:
            self.message_user(request, " ".join(e.messages), messages.ERROR)
        obj.refresh_from_db()

    # --- дані рейсу для розгляду ---
    @admin.display(description="рейс")
    def trip_link(self, obj):
        url = reverse("admin:trips_trip_change", args=[obj.trip_id])
        return format_html('<a href="{}">{}</a> · зараз «{}»', url, obj.trip, obj.trip.get_status_display())

    @admin.display(description="учасники")
    def participants(self, obj):
        t, o = obj.trip, obj.trip.order
        rows = [("Замовник", o.customer), ("Перевізник", t.carrier), ("Вантажовідправник", o.shipper),
                ("Вантажоодержувач", o.consignee)]
        body = format_html_join("", "<tr><th style='width:170px'>{}</th><td>{}, код {}</td></tr>",
                                ((label, c, c.code) for label, c in rows))
        driver = t.driver
        extra = format_html("<tr><th>Водій</th><td>{}, {}</td></tr><tr><th>Зчіпка</th><td>{} / {}</td></tr>",
                            driver.full_name if driver else "—", driver.phone if driver else "",
                            t.tractor.plate, t.trailer.plate if t.trailer_id else "—")
        return format_html("<table>{}{}</table>", body, extra)

    @admin.display(description="вага")
    def weights_view(self, obj):
        t = obj.trip
        f = lambda x: f"{num(x)} т" if x is not None else "—"  # noqa: E731
        shortage = t.shortage_t
        norm = ""
        if shortage is not None and t.loaded_t and shortage > t.loaded_t * services.SHORTAGE_NORM:
            norm = " — понад норму 0,5 %"
        return format_html("План {} · завантажено {} (талон {}) · вивантажено {} (талон {}) · недостача {}{}",
                           f(t.planned_t), f(t.loaded_t), t.loading_ticket or "—", f(t.unloaded_t),
                           t.unloading_ticket or "—", f(shortage), norm)

    @admin.display(description="пошкодження (акт)")
    def damage_view(self, obj):
        return obj.trip.damage_note or "—"

    @admin.display(description="фото з журналу")
    def photos_view(self, obj):
        photos = [e for e in obj.trip.events.filter(kind=TripEvent.Kind.PHOTO) if e.photo]
        if not photos:
            return "Фото немає"
        return format_html_join(mark_safe("<br>"), '<a href="{}" target="_blank">{} {}</a>',
                                ((e.photo.url, _dt(e.at), e.note) for e in photos))

    @admin.display(description="підписи е-ТТН")
    def signatures_view(self, obj):
        t = obj.trip
        return format_html("Відправник: {} · водій: {} · одержувач (і акт): {}",
                           _dt(t.signed_shipper_at), _dt(t.signed_driver_at), _dt(t.signed_consignee_at))

    @admin.display(description="трек")
    def track_view(self, obj):
        t = obj.trip
        count = t.positions.count()
        last = t.positions.order_by("-at").first()
        url = reverse("admin:trips_trip_change", args=[t.pk])
        text = f"GPS-точок: {count}" + (f", остання {_dt(last.at)} ({last.lat}, {last.lng})" if last else "")
        link = getattr(t, "share_link", None)
        share = format_html(' · <a href="{}" target="_blank">карта для складу</a>', link.path) if link else ""
        return format_html('{} · <a href="{}">трекінг у картці рейсу</a>{}', text, url, share)

    @admin.display(description="журнал рейсу")
    def events_view(self, obj):
        events = obj.trip.events.order_by("at")
        return format_html_join(mark_safe("<br>"), "{} · {} · {}",
                                ((_dt(e.at), e.get_kind_display(), e.note) for e in events))


@admin.register(SiteReport)
class SiteReportAdmin(admin.ModelAdmin):
    """Повідомлення складів (хвиля Д-1): скарги «машина не відповідає ТТН», затримки відвантаження,
    відмови в прийманні. Оператор бачить автора; перевізник у кабінеті — ні (для скарги)."""

    list_display = ["created_at", "kind", "reason", "trip_link", "company", "role", "reviewed_at"]
    list_filter = ["kind", ("reviewed_at", admin.EmptyFieldListFilter), "created_at"]
    search_fields = ["trip__ttn_number", "company__name", "note"]
    readonly_fields = ["trip", "kind", "reason", "note", "photo_view", "ready_at", "role", "company", "created_by",
                       "created_at", "reviewed_at"]
    fields = readonly_fields + ["operator_note"]
    actions = ["mark_reviewed"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="рейс")
    def trip_link(self, obj):
        return format_html('<a href="{}">{}</a>', reverse("admin:trips_trip_change", args=[obj.trip_id]),
                           obj.trip.ttn_number)

    @admin.display(description="фото")
    def photo_view(self, obj):
        return format_html('<a href="{}" target="_blank">відкрити</a>', obj.photo.url) if obj.photo else "—"

    @admin.action(description="Позначити розглянутими")
    def mark_reviewed(self, request, qs):
        from django.utils import timezone
        n = qs.filter(reviewed_at__isnull=True).update(reviewed_at=timezone.now())
        self.message_user(request, f"Позначено розглянутими: {n}.", messages.SUCCESS)
