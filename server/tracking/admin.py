from django.contrib import admin
from django.shortcuts import render
from django.urls import path
from django.utils.html import format_html
from django.utils.timezone import localtime

from trips.models import Trip

from .models import Position, ShareLink
from .services import VISIBLE, estimate_eta, last_position


@admin.register(Position)
class PositionAdmin(admin.ModelAdmin):
    list_display = ["trip", "at", "lat", "lng", "speed_kmh", "source"]
    list_filter = ["source"]
    search_fields = ["trip__ttn_number"]
    date_hierarchy = "at"
    autocomplete_fields = ["trip"]


@admin.register(ShareLink)
class ShareLinkAdmin(admin.ModelAdmin):
    list_display = ["trip", "open_link", "created_at", "valid_until"]
    search_fields = ["trip__ttn_number", "token"]
    autocomplete_fields = ["trip"]
    readonly_fields = ["open_link"]

    @admin.display(description="посилання")
    def open_link(self, obj):
        if not obj.pk:
            return "—"
        return format_html('<a href="{}" target="_blank">{}</a>', obj.path, obj.path)

    @admin.display(description="діє до")
    def valid_until(self, obj):
        expires = obj.expires_at()
        if expires is None:
            return "рейс триває"
        return f"{localtime(expires):%d.%m.%Y %H:%M}" + (" (не діє)" if obj.is_expired() else "")

    def get_urls(self):
        extra = [path("map/", self.admin_site.admin_view(self.map_view), name="tracking_map")]
        return extra + super().get_urls()

    def map_view(self, request):
        """Усі машини в дорозі на одній карті (для оператора; кабінети — окремо)."""
        rows = []
        for trip in Trip.objects.filter(status__in=VISIBLE).select_related(
            "allocation__order__unloading_point", "allocation__carrier", "tractor"
        ):
            p = last_position(trip)
            if not p:
                continue
            eta = estimate_eta(trip, p)
            rows.append({
                "ttn": trip.ttn_number, "status": trip.get_status_display(), "carrier": str(trip.carrier),
                "plate": trip.tractor.plate, "lat": float(p.lat), "lng": float(p.lng),
                "eta": localtime(eta).strftime("%d.%m %H:%M") if eta else "",
                "url": f"/admin/trips/trip/{trip.pk}/change/",
            })
        context = {**self.admin_site.each_context(request), "title": "Машини в дорозі", "rows": rows}
        return render(request, "tracking/admin_map.html", context)
