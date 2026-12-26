from django.contrib import admin

from .models import TripPayment


@admin.register(TripPayment)
class TripPaymentAdmin(admin.ModelAdmin):
    list_display = ("trip", "reserved_amount", "commission_percent", "reserved_at", "reserved_by")
    search_fields = ("trip__ttn_number",)
    readonly_fields = ("trip", "commission_percent", "reserved_amount", "reserved_at", "reserved_by")

    def has_add_permission(self, request):
        return False  # резерв робить замовник у кабінеті (згодом — банк)
