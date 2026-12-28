from django.contrib import admin
from django.urls import reverse

from .models import Point

LEAFLET = "https://unpkg.com/leaflet@1.9.4/dist/"


class _Asset:
    """Файл Leaflet з перевіркою цілісності (SRI): браузер не виконає підмінений файл з CDN.
    Хеші — ті самі, що у web/src/lib/leaflet.ts (версія 1.9.4)."""

    def __init__(self, html):
        self.html = html

    def __html__(self):
        return self.html

    def __eq__(self, other):
        return isinstance(other, _Asset) and other.html == self.html

    def __hash__(self):
        return hash(self.html)


LEAFLET_CSS = _Asset(
    f'<link rel="stylesheet" href="{LEAFLET}leaflet.css" integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="anonymous">'
)
LEAFLET_JS = _Asset(f'<script src="{LEAFLET}leaflet.js" integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin="anonymous"></script>')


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
        css = {"all": [LEAFLET_CSS]}
        js = [LEAFLET_JS, "points/point_map.js"]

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
