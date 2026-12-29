from django.contrib import admin

from .models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    """Лише перегляд: оператор бачить, що й кому платформа повідомила."""

    list_display = ["created_at", "user", "company", "kind", "text", "urgent", "read_at"]
    list_filter = ["kind", "urgent"]
    search_fields = ["text", "user__email", "company__name"]
    list_select_related = ["user", "company"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


# --- push водію (рішення 29.12.2026) ----------------------------------------------------------------

from .models import DriverNotice, DriverPushSubscription  # noqa: E402


@admin.register(DriverNotice)
class DriverNoticeAdmin(admin.ModelAdmin):
    """Лише перегляд: що й коли платформа повідомила водію і чи дійшов push."""

    list_display = ["created_at", "driver", "trip", "kind", "text", "sound", "pushed", "read_at"]
    list_filter = ["kind", "sound"]
    search_fields = ["text", "driver__last_name", "trip__ttn_number"]
    list_select_related = ["driver", "trip"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(DriverPushSubscription)
class DriverPushSubscriptionAdmin(admin.ModelAdmin):
    """Підписки телефонів водіїв. Ключі браузера не показуємо; вимкнути — зняти «діє»."""

    list_display = ["access", "is_active", "disabled_reason", "user_agent", "created_at", "last_success_at"]
    list_filter = ["is_active"]
    fields = ["access", "is_active", "disabled_reason", "user_agent", "failures", "created_at", "last_success_at"]
    readonly_fields = ["access", "disabled_reason", "user_agent", "failures", "created_at", "last_success_at"]

    def has_add_permission(self, request):
        return False
