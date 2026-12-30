from django.contrib import admin

from .filters import describe
from .models import SavedSearch


@admin.register(SavedSearch)
class SavedSearchAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "company", "notify", "filters", "last_notified_at", "pending")
    list_filter = ("notify",)
    search_fields = ("name", "user__email", "company__name")
    raw_id_fields = ("user", "company", "pending_order")

    @admin.display(description="фільтри")
    def filters(self, obj):
        return describe(obj.params)


# --- посилання на замовлення для знайомих перевізників (рішення 30.12.2026) ----------------------
from .models import OrderShareLink  # noqa: E402


@admin.register(OrderShareLink)
class OrderShareLinkAdmin(admin.ModelAdmin):
    """Лише перегляд: посилання видає й відкликає замовник у кабінеті. Секрету посилання тут немає."""

    list_display = ("order", "kind", "state", "trips", "rate", "company_code", "expires_at", "created_at",
                    "accepted_company")
    list_filter = ("kind",)
    search_fields = ("order__number", "company_code", "accepted_company__name")
    raw_id_fields = ("order", "created_by", "revoked_by", "accepted_by", "accepted_company", "allocation")
    exclude = ("token_hash", "salt")

    @admin.display(description="стан")
    def state(self, obj):
        return obj.status_display

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
