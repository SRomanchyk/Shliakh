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
