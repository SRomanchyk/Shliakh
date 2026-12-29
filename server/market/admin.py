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
