from django.contrib import admin

from .models import CompanyTariff, Invoice, TripPayment


@admin.register(CompanyTariff)
class CompanyTariffAdmin(admin.ModelAdmin):
    """Індивідуальна плата платформи для замовника на період: пільги й домовленості з клієнтами.
    Зарезервовані рейси не перераховуються — ставка фіксується в резерві."""
    list_display = ("company", "fee_per_t", "valid_from", "valid_to", "welcome", "note", "created_by")
    list_filter = ("welcome",)
    search_fields = ("company__name", "company__code")
    autocomplete_fields = ("company",)
    readonly_fields = ("welcome", "created_at", "created_by")
    fields = ("company", "fee_per_t", "valid_from", "valid_to", "note", "welcome", "created_at", "created_by")

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(TripPayment)
class TripPaymentAdmin(admin.ModelAdmin):
    list_display = ("trip", "reserved_amount", "fee_per_t", "commission_percent", "reserved_at", "reserved_by")
    search_fields = ("trip__ttn_number",)
    readonly_fields = ("trip", "fee_per_t", "commission_percent", "reserved_amount", "reserved_at", "reserved_by")

    def has_add_permission(self, request):
        return False  # резерв робить замовник у кабінеті (згодом — банк)


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("number", "kind", "date", "issuer_display", "payer", "trip", "total", "vat")
    list_filter = ("kind", "year")
    search_fields = ("number", "trip__ttn_number", "payer__name", "issuer__name")
    readonly_fields = ("kind", "trip", "issuer", "payer", "year", "seq", "number", "date", "description",
                       "quantity", "unit", "price", "idle_description", "idle_hours", "idle_price", "idle_total",
                       "unloading_idle_description", "unloading_idle_hours", "unloading_idle_price",
                       "unloading_idle_total", "issuer_details", "payer_details",
                       "total", "vat", "vat_payer", "created_at")

    @admin.display(description="виставник")
    def issuer_display(self, obj):
        return obj.issuer or "Платформа"

    def has_add_permission(self, request):
        return False  # рахунки виставляються автоматично при доставці рейсу

    def has_change_permission(self, request, obj=None):
        return False  # номер, дата й суми не змінюються після створення

    def has_delete_permission(self, request, obj=None):
        return False
