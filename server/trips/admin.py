from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.timezone import localtime

from orders.models import num

from . import compensation, services
from .models import Compensation, Dispute, SiteReport, Trip, TripChangeRequest, TripEvent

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
    fields = ["created_at", "reason", "opened_company", "claim_amount", "state", "resolution"]
    readonly_fields = fields
    can_delete = False
    show_change_link = True
    verbose_name_plural = "Спори"

    def has_add_permission(self, request, obj=None):
        return False



@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ["ttn_number", "date", "order_link", "carrier_name", "tractor_plate", "trailer_plate",
                    "driver", "weights", "status", "open_disputes", "incident_since"]
    list_filter = ["status", "allocation__carrier", "allocation__order__number"]
    search_fields = ["ttn_number", "platform_code", "tractor__plate", "trailer__plate", "driver__last_name"]
    date_hierarchy = "date"
    autocomplete_fields = ["allocation", "tractor", "trailer", "driver"]
    readonly_fields = ["ttn_number", "platform_code", "status", "ttn_view", "tracking_view", "arrived_loading_at",
                       "departed_loading_at",
                       "arrived_unloading_at", "delivered_at", "open_disputes", "disputed_amount", "incident_since",
                       "incident_note"]
    inlines = [TripEventInline, DisputeInline]
    actions = ["act_arrive_loading", "act_load", "act_arrive_unloading", "act_deliver", "act_share"]
    fieldsets = [
        (None, {"fields": [("ttn_number", "platform_code", "status"), "allocation", "date"]}),
        ("Позначки", {"fields": [("open_disputes", "disputed_amount"), ("incident_since", "incident_note")]}),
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
    list_display = ["trip", "at", "kind", "status", "note", "delay_min", "air_alert"]
    list_filter = ["kind", "status", "air_alert"]
    search_fields = ["trip__ttn_number", "note"]
    autocomplete_fields = ["trip"]


# --- Спори (ОП-3) ----------------------------------------------------------------------------

class DisputeStateFilter(admin.SimpleListFilter):
    """Черга спорів: за замовчуванням — ті, що чекають оператора (передані й у розгляді)."""

    title = "стан"
    parameter_name = "state"

    def lookups(self, request, model_admin):
        return [("operator", "Чекають оператора"), ("active", "Усі відкриті"), *Dispute.State.choices, ("all", "Усі")]

    def choices(self, changelist):
        value = self.value() or "operator"
        for lookup, title in self.lookup_choices:
            yield {
                "selected": value == lookup,
                "query_string": changelist.get_query_string({self.parameter_name: lookup}),
                "display": title,
            }

    def queryset(self, request, queryset):
        value = self.value() or "operator"
        if value == "operator":
            return queryset.filter(state__in=Dispute.WITH_OPERATOR)
        if value == "active":
            return queryset.filter(state__in=Dispute.ACTIVE)
        if value in Dispute.State.values:
            return queryset.filter(state=value)
        return queryset


DECISIONS = [
    ("", "— не змінювати —"),
    ("review", "Взяти в розгляд"),
    ("resolved", "Задовольнити вимогу (рішення рекомендаційне)"),
    ("rejected", "Відхилити вимогу (рішення рекомендаційне)"),
]


class DisputeForm(forms.ModelForm):
    decision = forms.ChoiceField(label="рішення", choices=DECISIONS, required=False)

    class Meta:
        model = Dispute
        fields = ["resolution", "decision_amount"]

    def clean(self):
        data = super().clean()
        decision = data.get("decision")
        if decision in ("resolved", "rejected") and not (data.get("resolution") or "").strip():
            self.add_error("resolution", "Напишіть текст рішення: його побачать усі учасники рейсу.")
        if decision == "review" and self.instance.state not in (Dispute.State.OPEN, Dispute.State.ESCALATED):
            self.add_error("decision", "У розгляд можна взяти спір, що чекає відповіді або переданий оператору.")
        return data


def _dt(value):
    return localtime(value).strftime("%d.%m.%Y %H:%M") if value else "—"


def _uah(value):
    return f"{num(value)} грн" if value is not None else "—"


@admin.register(Dispute)
class DisputeAdmin(admin.ModelAdmin):
    form = DisputeForm
    list_display = ["created_at", "trip", "reason", "opened_company", "opened_role", "claim_amount", "state",
                    "deadline"]
    list_filter = [DisputeStateFilter, "reason"]
    search_fields = ["trip__ttn_number", "description", "opened_company__name"]
    list_select_related = ["trip", "opened_company"]
    info_fields = ["trip_link", "state", "reason", "description", "claim_view", "opened_company", "opened_role",
                   "opened_by", "created_at", "response_due_at", "response_view", "escalation_view",
                   "attachments_view", "participants", "weights_view", "idle_view", "damage_view", "photos_view",
                   "signatures_view", "track_view", "events_view", "resolved_by", "decided_at", "acceptance_view",
                   "resolved_at"]

    def has_add_permission(self, request):
        return False  # спір відкриває учасник рейсу з кабінету

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.state not in (Dispute.State.OPEN, Dispute.State.ESCALATED, Dispute.State.REVIEW):
            return self.info_fields + ["resolution", "decision_amount"]
        return self.info_fields

    def get_fieldsets(self, request, obj=None):
        open_for_decision = obj and obj.state in (Dispute.State.OPEN, Dispute.State.ESCALATED, Dispute.State.REVIEW)
        decision = ["decision", "resolution", "decision_amount"] if open_for_decision else ["resolution",
                                                                                              "decision_amount"]
        return [
            ("Спір", {"fields": ["trip_link", ("state", "reason"), "description", "claim_view",
                                 ("opened_company", "opened_role", "opened_by"), ("created_at", "response_due_at"),
                                 "response_view", "escalation_view", "attachments_view"]}),
            ("Дані рейсу", {"fields": ["participants", "weights_view", "idle_view", "damage_view", "photos_view",
                                       "signatures_view", "track_view", "events_view"]}),
            ("Рішення оператора", {"fields": decision + ["resolved_by", "decided_at", "acceptance_view",
                                                         "resolved_at"],
                                   "description": "Рішення рекомендаційне: сторони мають кілька днів, щоб заперечити "
                                                  "(налаштування DISPUTE_ACCEPTANCE_DAYS), мовчання — прийнято. "
                                                  "Сума рахунку на фрахт не змінюється; компенсація — окремими "
                                                  "документами. На час спору заморожено лише суму вимоги."}),
        ]

    def save_model(self, request, obj, form, change):
        decision = form.cleaned_data.get("decision")
        try:
            if decision == "review":
                services.take_dispute(obj, request.user)
                Dispute.objects.filter(pk=obj.pk).update(resolution=obj.resolution,
                                                         decision_amount=obj.decision_amount)
            elif decision in ("resolved", "rejected"):
                services.resolve_dispute(obj, obj.resolution, request.user, reject=decision == "rejected",
                                         amount=obj.decision_amount)
            else:
                super().save_model(request, obj, form, change)  # чернетка тексту рішення
        except ValidationError as e:
            self.message_user(request, " ".join(e.messages), messages.ERROR)
        obj.refresh_from_db()

    @admin.display(description="строк")
    def deadline(self, obj):
        if obj.state == Dispute.State.OPEN:
            return f"відповідь до {_dt(obj.response_due_at)}"
        if obj.state == Dispute.State.DECIDED:
            return f"заперечити до {_dt(obj.acceptance_due_at)}"
        return "—"

    @admin.display(description="сума вимоги (заморожено)")
    def claim_view(self, obj):
        if obj.claim_amount is None:
            return "Не вказано — резерв не заморожено"
        return _uah(obj.claim_amount) + (" (пораховано системою)" if obj.claim_computed else "")

    @admin.display(description="відповідь другої сторони")
    def response_view(self, obj):
        if not obj.response:
            return f"Чекаємо: {Dispute.Role(obj.respondent_role).label.lower()} {obj.respondent_company}"
        return format_html("{} · {} · {}: {}", _dt(obj.responded_at), obj.responded_company,
                           obj.get_response_display(), obj.response_text or "—")

    @admin.display(description="передано оператору")
    def escalation_view(self, obj):
        if not obj.escalated_at:
            return "—"
        return f"{_dt(obj.escalated_at)}: {obj.get_escalation_reason_display() or '—'}"

    @admin.display(description="докази сторін")
    def attachments_view(self, obj):
        files = list(obj.attachments.select_related("company"))
        if not files:
            return "Файлів немає"
        return format_html_join(mark_safe("<br>"), '<a href="{}" target="_blank">{}</a> · {} · {}',
                                ((f.file.url, f.filename, f.company, _dt(f.created_at)) for f in files))

    @admin.display(description="простій")
    def idle_view(self, obj):
        idle = services.idle_time(obj.trip, with_alerts=True)
        alert = " · під час стоянки була повітряна тривога" if idle["air_alert"] else ""
        return f"Понад норму {num(idle['over_hours'])} год, {_uah(idle['amount'])}{alert}"

    @admin.display(description="прийняття рішення")
    def acceptance_view(self, obj):
        if not obj.decided_at:
            return "—"
        parts = [f"заперечити до {_dt(obj.acceptance_due_at)}",
                 f"замовник: {_dt(obj.customer_accepted_at) if obj.customer_accepted_at else 'не прийняв'}",
                 f"перевізник: {_dt(obj.carrier_accepted_at) if obj.carrier_accepted_at else 'не прийняв'}"]
        if obj.objected_at:
            parts.append(f"заперечив {obj.objected_company} {_dt(obj.objected_at)}: {obj.objection_text}")
        return " · ".join(parts)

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
        if shortage is not None and t.loaded_t and compensation.shortage_over_norm(t):
            # норма убутку й похибка ваг — із замовлення (компенсації, ПС-11)
            norm = f" — понад норму {num(t.allocation.loss_norm_percent + t.order.scale_tolerance_percent)} %"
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


@admin.register(TripChangeRequest)
class TripChangeRequestAdmin(admin.ModelAdmin):
    """Запити на зміну рейсу (ПС-21): оператор лише переглядає — подають і відповідають сторони в кабінетах."""

    list_display = ["created_at", "trip", "kind", "state", "requested_company", "approver_side", "deadline",
                    "applied_at"]
    list_filter = ["kind", "state", "after_loading"]
    search_fields = ["trip__ttn_number", "requested_company__name", "reason"]
    list_select_related = ["trip", "requested_company"]
    readonly_fields = [f.name for f in TripChangeRequest._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --- Компенсації (задача 2.7): оператор бачить претензії й акти; формуються вони зі спорів ---

@admin.register(Compensation)
class CompensationAdmin(admin.ModelAdmin):
    list_display = ("number", "kind", "state", "trip", "claimed_amount", "amount", "method", "withheld_amount",
                    "customer_signed_at", "carrier_signed_at")
    list_filter = ("state", "kind", "method")
    search_fields = ("number", "trip__ttn_number")
    readonly_fields = [f.name for f in Compensation._meta.fields]
    list_select_related = ("trip",)

    def has_add_permission(self, request):
        return False  # компенсація народжується зі спору (trips/compensation.py)

    def has_change_permission(self, request, obj=None):
        return False

# переадресація: доплата — пропозиції складу змінити маршрут (оператор лише переглядає)
from .proposal_models import TripRouteProposal  # noqa: E402


@admin.register(TripRouteProposal)
class TripRouteProposalAdmin(admin.ModelAdmin):
    list_display = ["created_at", "trip", "kind", "company", "side", "state", "answered_at"]
    list_filter = ["kind", "state", "side"]
    search_fields = ["trip__ttn_number", "company__name", "reason"]
    list_select_related = ["trip", "company"]
    readonly_fields = [f.name for f in TripRouteProposal._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

# --- карта: координати й відгуки — відгуки перевізників про замовників (лише перегляд оператором) -----
from .models import CustomerReview  # noqa: E402


@admin.register(CustomerReview)
class CustomerReviewAdmin(admin.ModelAdmin):
    list_display = ["trip", "customer", "carrier", "rating", "payment", "idle", "weight", "created_at", "replied_at"]
    list_filter = ["rating"]
    search_fields = ["customer__name", "carrier__name", "trip__ttn_number", "comment"]
    list_select_related = ["trip", "customer", "carrier"]
    readonly_fields = ["trip", "customer", "carrier", "author", "rating", "payment", "idle", "weight", "comment",
                       "created_at", "updated_at", "reply", "replied_at", "reply_author"]

    def has_add_permission(self, request):
        return False
