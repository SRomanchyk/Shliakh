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


# --- Коригування рахунків (хвиля 6): billing/corrections.py ------------------------------------------

from django.contrib import messages  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402

from .models import InvoiceCorrection, TripWeightCorrection  # noqa: E402


@admin.register(TripWeightCorrection)
class TripWeightCorrectionAdmin(admin.ModelAdmin):
    """Оператор виправляє вагу доставленого рейсу за талоном зважування. Рейс отримує нову вагу, а виставлені
    рахунки (фрахт і плата платформи) — коригування «було / стало». Запис не змінюється й не видаляється."""
    list_display = ("trip", "old_loaded_t", "loaded_t", "old_unloaded_t", "unloaded_t", "ticket", "created_at",
                    "created_by")
    search_fields = ("trip__ttn_number", "ticket")
    raw_id_fields = ("trip", "dispute")
    fields = ("trip", "loaded_t", "unloaded_t", "ticket", "reason", "dispute")

    def get_readonly_fields(self, request, obj=None):
        if obj:
            return ("trip", "old_loaded_t", "loaded_t", "old_unloaded_t", "unloaded_t", "ticket", "reason",
                    "dispute", "created_at", "created_by")
        return ()

    def get_fields(self, request, obj=None):
        if obj:
            return ("trip", ("old_loaded_t", "loaded_t"), ("old_unloaded_t", "unloaded_t"), "ticket", "reason",
                    "dispute", "created_at", "created_by")
        return self.fields

    def save_model(self, request, obj, form, change):
        if change:
            return
        from . import corrections

        try:
            fix = corrections.correct_weight(obj.trip, loaded_t=obj.loaded_t, unloaded_t=obj.unloaded_t,
                                             ticket=obj.ticket, reason=obj.reason, user=request.user,
                                             dispute=obj.dispute)
        except ValidationError as e:
            self.message_user(request, " ".join(e.messages), messages.ERROR)
            obj.pk = None
            return
        obj.pk = fix.pk
        made = fix.invoice_corrections.count()
        self.message_user(request, f"Вагу виправлено. Коригувань до рахунків: {made}.", messages.SUCCESS)

    def response_add(self, request, obj, post_url_continue=None):
        if obj.pk is None:
            from django.http import HttpResponseRedirect

            return HttpResponseRedirect(request.path)
        return super().response_add(request, obj, post_url_continue)

    def has_change_permission(self, request, obj=None):
        return obj is None and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InvoiceCorrection)
class InvoiceCorrectionAdmin(admin.ModelAdmin):
    """Коригування до рахунків формуються автоматично: виправлення ваги, підписаний акт коригування простою,
    доплата за зміну маршруту після рахунку. Змінити чи видалити не можна."""
    list_display = ("number", "date", "invoice", "reason", "before_total", "after_total", "difference", "vat")
    list_filter = ("reason", "year")
    search_fields = ("number", "invoice__number", "trip__ttn_number", "payer__name", "issuer__name")
    readonly_fields = [f.name for f in InvoiceCorrection._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
