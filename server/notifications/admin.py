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


# --- Документи ТЗ і черга оператора (розрив 11) ----------------------------------------------------------

from django.contrib import messages  # noqa: E402
from django.utils import timezone  # noqa: E402
from django.utils.html import format_html  # noqa: E402

from .models import OperatorAlert  # noqa: E402


@admin.register(OperatorAlert)
class OperatorAlertAdmin(admin.ModelAdmin):
    """Сповіщення оператору: скарги, спори, документи на перевірку. Опрацьоване — позначити дією."""

    list_display = ["created_at", "kind", "text_link", "urgent", "seen_at"]
    list_filter = [("seen_at", admin.EmptyFieldListFilter), "kind", "urgent"]
    search_fields = ["text"]
    actions = ["mark_seen"]

    @admin.display(description="текст")
    def text_link(self, obj):
        return format_html('<a href="{}">{}</a>', obj.link, obj.text) if obj.link else obj.text

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.action(description="Позначити опрацьованими")
    def mark_seen(self, request, qs):
        n = qs.filter(seen_at__isnull=True).update(seen_at=timezone.now())
        self.message_user(request, f"Позначено опрацьованими: {n}.", messages.SUCCESS)
