from django.contrib import admin

from .models import PointQueueSettings, Visit


@admin.register(Visit)
class VisitAdmin(admin.ModelAdmin):
    list_display = ["trip", "side", "point", "state", "slot_start", "arrived_at", "called_at", "late", "far"]
    list_filter = ["state", "side", "late", "far", "unbooked", "idle_from_call"]
    search_fields = ["trip__ttn_number", "point__name", "trip__tractor__plate"]
    raw_id_fields = ["trip", "point", "booked_by", "called_by"]
    date_hierarchy = "created_at"


@admin.register(PointQueueSettings)
class PointQueueSettingsAdmin(admin.ModelAdmin):
    list_display = ["point", "side", "queue_mode", "queue_required", "throughput_per_hour", "late_tolerance_min",
                    "paused_at", "pause_reason"]
    list_filter = ["side", "queue_mode", "queue_required"]
    search_fields = ["point__name"]
    raw_id_fields = ["point", "paused_by"]
