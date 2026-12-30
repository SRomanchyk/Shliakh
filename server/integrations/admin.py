"""Адмінка оператора: ключі API, підписки, відправлення подій, зовнішні коди.

Ключі й секрети тут не видно (у базі — лише відбиток і зашифрований секрет). Створює ключі й підписки
адміністратор компанії в кабінеті; оператор може лише переглянути, відкликати ключ чи вимкнути підписку.
"""

from django.contrib import admin, messages
from django.utils import timezone

from audit.services import log

from .models import ApiKey, ExternalRef, WebhookDelivery, WebhookSubscription


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "key_prefix", "scope", "created_at", "last_used_at", "revoked_at"]
    list_filter = ["scope", "revoked_at"]
    search_fields = ["name", "key_prefix", "company__name", "company__code"]
    list_select_related = ["company"]
    readonly_fields = ["company", "name", "scope", "key_prefix", "created_by", "created_at", "last_used_at",
                       "revoked_at", "revoked_by"]
    exclude = ["key_hash"]
    actions = ["revoke"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Відкликати вибрані ключі")
    def revoke(self, request, queryset):
        n = 0
        for key in queryset.filter(revoked_at__isnull=True):
            key.revoked_at, key.revoked_by = timezone.now(), request.user
            key.save(update_fields=["revoked_at", "revoked_by"])
            log(request.user, "api_key_revoked", key, f"Оператор відкликав ключ API «{key.name}»", company=key.company)
            n += 1
        self.message_user(request, f"Відкликано ключів: {n}", messages.SUCCESS)


class DeliveryInline(admin.TabularInline):
    model = WebhookDelivery
    fields = ["created_at", "event", "state", "attempts", "last_status", "last_error"]
    readonly_fields = fields
    extra = 0
    max_num = 0
    ordering = ["-created_at"]
    show_change_link = True

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WebhookSubscription)
class WebhookSubscriptionAdmin(admin.ModelAdmin):
    list_display = ["company", "url", "is_active", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["url", "company__name", "company__code"]
    list_select_related = ["company"]
    readonly_fields = ["company", "url", "events", "secret_hint", "created_by", "created_at", "updated_at"]
    exclude = ["secret_encrypted"]
    inlines = [DeliveryInline]

    def has_add_permission(self, request):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "is_active" in form.changed_data:
            log(request.user, "webhook_changed", obj,
                f"Оператор {'увімкнув' if obj.is_active else 'вимкнув'} підписку на події {obj.url}",
                company=obj.company)


@admin.register(WebhookDelivery)
class WebhookDeliveryAdmin(admin.ModelAdmin):
    list_display = ["created_at", "company", "event", "state", "attempts", "next_attempt_at", "last_status"]
    list_filter = ["state", "event"]
    search_fields = ["company__name", "subscription__url", "event_id"]
    list_select_related = ["company", "subscription"]
    readonly_fields = [f.name for f in WebhookDelivery._meta.fields]
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ExternalRef)
class ExternalRefAdmin(admin.ModelAdmin):
    list_display = ["company", "system", "object_type", "object_id", "external_code", "created_at"]
    list_filter = ["system", "object_type"]
    search_fields = ["external_code", "company__name", "company__code"]
    list_select_related = ["company"]
    readonly_fields = ["created_by", "created_at"]
