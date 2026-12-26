from django.contrib import admin
from django.contrib.admin.models import LogEntry

from .models import AuditEntry


class ReadOnlyAdmin(admin.ModelAdmin):
    """Журнал лише для читання: записи не додаються, не змінюються й не видаляються."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditEntry)
class AuditEntryAdmin(ReadOnlyAdmin):
    list_display = ["at", "user", "company", "action", "object_repr", "message"]
    list_filter = ["action", "at"]
    search_fields = ["message", "object_repr", "user__email", "company__name", "company__code"]
    date_hierarchy = "at"
    list_select_related = ["user", "company"]


@admin.register(LogEntry)
class AdminLogEntryAdmin(ReadOnlyAdmin):
    """Правки, які оператори зробили через цю адмінку (вбудований журнал Django)."""

    list_display = ["action_time", "user", "content_type", "object_repr", "action_flag", "change_message_text"]
    list_filter = ["action_flag", "content_type"]
    search_fields = ["object_repr", "user__email"]
    date_hierarchy = "action_time"

    @admin.display(description="що змінено")
    def change_message_text(self, obj):
        return obj.get_change_message()
