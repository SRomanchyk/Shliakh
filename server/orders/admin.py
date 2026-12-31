from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from . import services
from .models import Allocation, CargoType, ContractRevision, Offer, Order, num


def run_action(modeladmin, request, queryset, func, done):
    ok = 0
    for obj in queryset:
        try:
            func(obj)
            ok += 1
        except ValidationError as e:
            modeladmin.message_user(request, f"{obj}: {' '.join(e.messages)}", messages.ERROR)
    if ok:
        modeladmin.message_user(request, f"{done}: {ok}", messages.SUCCESS)


@admin.register(CargoType)
class CargoTypeAdmin(admin.ModelAdmin):
    list_display = ["name", "default_body", "needs_temperature", "vat_rate"]
    search_fields = ["name"]


class OfferInline(admin.TabularInline):
    model = Offer
    extra = 0
    fields = ["carrier", "rate", "trips", "comment", "status"]
    readonly_fields = ["status"]
    autocomplete_fields = ["carrier"]


class AllocationInline(admin.TabularInline):
    model = Allocation
    extra = 0
    fields = ["carrier", "trips", "rate", "contract_number", "contract_status", "signed_at", "own_fleet"]
    readonly_fields = ["contract_status", "signed_at", "own_fleet"]  # власний транспорт — лише з кабінету
    autocomplete_fields = ["carrier"]


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["number", "cargo_name", "volume", "route", "customer", "period", "trips_progress",
                    "weight_progress", "status"]
    list_display_links = ["number", "cargo_name"]
    list_filter = ["status", "body", "cargo_type", "customer"]
    search_fields = ["number", "cargo_name", "customer__name", "shipper__name", "consignee__name"]
    autocomplete_fields = ["customer", "shipper", "consignee", "loading_point", "unloading_point", "cargo_type"]
    readonly_fields = ["number", "status", "planned_trips_display"]
    inlines = [OfferInline, AllocationInline]
    actions = ["action_publish"]
    fieldsets = [
        (None, {"fields": [("number", "status"), "customer"]}),
        ("Звідки й куди", {"fields": [("shipper", "loading_point"), ("consignee", "unloading_point"), "distance_km"]}),
        ("Вантаж", {"fields": [
            "cargo_type", "cargo_name", ("cargo_price_per_t", "vat_rate"), "packaging", "accompanying_docs",
        ]}),
        ("Обсяг і перевезення", {"fields": [
            ("total_t", "trip_t", "planned_trips_display"), ("body", "temperature"), ("date_from", "date_to"),
            ("loading_time_from", "loading_time_to"),  # години вікна завантаження (хвиля 4)
        ]}),
        ("Ставка", {"fields": [("rate_unit", "budget_rate")]}),
        ("Простої", {"fields": [("loading_free_hours", "loading_idle_rate"), ("unloading_free_hours", "unloading_idle_rate")]}),
        ("Скасування рейсу замовником", {"fields": ["idle_run_percent"]}),
        ("Примітки", {"fields": ["notes"]}),
    ]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="обсяг")
    def volume(self, obj):
        return f"{num(obj.total_t)} т"

    @admin.display(description="маршрут")
    def route(self, obj):
        return f"{obj.loading_point} → {obj.unloading_point}"

    @admin.display(description="період")
    def period(self, obj):
        return f"{obj.date_from:%d.%m}–{obj.date_to:%d.%m.%Y}"

    @admin.display(description="рейсів розподілено")
    def trips_progress(self, obj):
        return f"{obj.allocated_trips} з {obj.planned_trips}"

    @admin.display(description="доставлено за вагою")
    def weight_progress(self, obj):
        from trips.models import order_progress  # рейси — окремий модуль поверх замовлень

        p = order_progress(obj)
        return f"{num(p['delivered_t'])} з {num(obj.total_t)} т ({p['percent']} %)"

    @admin.display(description="рейсів за планом")
    def planned_trips_display(self, obj):
        return obj.planned_trips if obj.pk else "—"

    @admin.action(description="Опублікувати для перевізників")
    def action_publish(self, request, queryset):
        run_action(self, request, queryset, services.publish, "Опубліковано")


@admin.register(Offer)
class OfferAdmin(admin.ModelAdmin):
    list_display = ["order", "carrier", "rate_display", "trips", "status", "created_at"]
    list_filter = ["status", "carrier"]
    search_fields = ["order__number", "carrier__name"]
    autocomplete_fields = ["order", "carrier"]
    actions = ["action_accept"]

    @admin.display(description="ставка")
    def rate_display(self, obj):
        return f"{num(obj.rate)} {obj.order.rate_suffix}"

    @admin.action(description="Прийняти пропозицію (усі запропоновані рейси)")
    def action_accept(self, request, queryset):
        run_action(self, request, queryset, services.accept_offer, "Прийнято пропозицій")


class ContractRevisionInline(admin.TabularInline):
    """Узгодження договору (хвиля 5): редакції лише для перегляду — їх створюють сторони в кабінеті."""

    model = ContractRevision
    fk_name = "allocation"
    extra = 0
    can_delete = False
    fields = ["number", "status", "company", "author", "created_at", "comment", "terms", "decided_by",
              "decided_at", "decision_comment"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Allocation)
class AllocationAdmin(admin.ModelAdmin):
    inlines = [ContractRevisionInline]  # узгодження договору (хвиля 5)
    list_display = ["order", "carrier", "trips", "rate_display", "amount_display", "contract_number", "contract_status",
                    "own_fleet"]
    list_filter = ["contract_status", "own_fleet", "carrier"]  # власний транспорт
    search_fields = ["order__number", "carrier__name", "contract_number"]
    autocomplete_fields = ["order", "carrier"]
    readonly_fields = ["offer", "contract_status", "signed_at", "own_fleet"]
    actions = ["action_sign_customer", "action_sign_carrier"]

    @admin.display(description="ставка")
    def rate_display(self, obj):
        return f"{num(obj.rate)} {obj.order.rate_suffix}"

    @admin.display(description="сума фрахту, грн")
    def amount_display(self, obj):
        return f"{obj.amount:,.0f}".replace(",", " ")

    @admin.action(description="Підписати договір-заявку від замовника (імітація КЕП)")
    def action_sign_customer(self, request, queryset):
        run_action(self, request, queryset, lambda a: services.sign_contract(a, "customer"), "Підписано замовником")

    @admin.action(description="Підписати договір-заявку від перевізника (імітація КЕП)")
    def action_sign_carrier(self, request, queryset):
        run_action(self, request, queryset, lambda a: services.sign_contract(a, "carrier"), "Підписано перевізником")
