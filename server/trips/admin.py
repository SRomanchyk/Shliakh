from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils.html import format_html, format_html_join

from orders.models import num

from . import services
from .models import Trip, TripEvent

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


@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ["ttn_number", "date", "order_link", "carrier_name", "tractor_plate", "trailer_plate",
                    "driver", "weights", "status"]
    list_filter = ["status", "allocation__carrier", "allocation__order__number"]
    search_fields = ["ttn_number", "tractor__plate", "trailer__plate", "driver__last_name"]
    date_hierarchy = "date"
    autocomplete_fields = ["allocation", "tractor", "trailer", "driver"]
    readonly_fields = ["ttn_number", "status", "ttn_view", "arrived_loading_at", "departed_loading_at",
                       "arrived_unloading_at", "delivered_at"]
    inlines = [TripEventInline]
    actions = ["act_arrive_loading", "act_load", "act_arrive_unloading", "act_deliver"]
    fieldsets = [
        (None, {"fields": [("ttn_number", "status"), "allocation", "date"]}),
        ("Зчіпка й водій", {"fields": ["tractor", "trailer", "driver"]}),
        ("Вага", {"fields": [("planned_t", "loaded_t", "loading_ticket"), ("unloaded_t", "unloading_ticket")]}),
        ("Час", {"fields": [("arrived_loading_at", "departed_loading_at"), "eta_unloading_at",
                            ("arrived_unloading_at", "delivered_at")]}),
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

    @admin.action(description="Вивантажено (вага з поля «вивантажено»)")
    def act_deliver(self, request, qs):
        run_action(self, request, qs, lambda t, u: services.deliver(t, t.unloaded_t, t.unloading_ticket, u), "Доставлено")


@admin.register(TripEvent)
class TripEventAdmin(admin.ModelAdmin):
    list_display = ["trip", "at", "kind", "status", "note", "delay_min"]
    list_filter = ["kind", "status"]
    search_fields = ["trip__ttn_number", "note"]
    autocomplete_fields = ["trip"]
