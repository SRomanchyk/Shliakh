from django.contrib import admin
from django.urls import reverse

from .models import Point

LEAFLET = "https://unpkg.com/leaflet@1.9.4/dist/"


@admin.register(Point)
class PointAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "kind", "use", "hours", "ramps", "has_scales", "is_active"]
    list_filter = ["use", "kind", "has_scales", "queue_required", "is_active", "company"]
    search_fields = ["name", "address", "company__name", "contact_name"]
    autocomplete_fields = ["company"]
    fieldsets = [
        (None, {"fields": ["company", "name", ("kind", "use"), "is_active"]}),
        ("Адреса й координати", {"fields": ["address", ("lat", "lng"), "entrance_note"]}),
        ("Робота точки", {"fields": [
            "hours", "ramps", ("has_scales", "scales_max_t"), "queue_required",
        ]}),
        ("Контакт", {"fields": [("contact_name", "contact_phone")]}),
    ]

    class Media:
        css = {"all": [LEAFLET + "leaflet.css"]}
        js = [LEAFLET + "leaflet.js", "points/point_map.js"]

    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        cl = getattr(response, "context_data", {}).get("cl")
        if cl is not None:
            response.context_data["points_map_data"] = [
                {
                    "name": p.name,
                    "company": str(p.company),
                    "use": p.use,
                    "use_label": p.get_use_display(),
                    "lat": float(p.lat),
                    "lng": float(p.lng),
                    "url": reverse("admin:points_point_change", args=[p.pk]),
                }
                for p in cl.queryset.select_related("company")
            ]
        return response
