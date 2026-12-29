from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from queues.models import PointQueueSettings  # два потоки черги

from . import services
from .models import Point, PointClaim, PointCorrection, PointLink, Territory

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


class PointLinkInline(admin.TabularInline):
    model = PointLink
    extra = 0
    autocomplete_fields = ["company"]
    fields = ["company", "source", "created_at"]
    readonly_fields = ["created_at"]


class PointClaimInline(admin.TabularInline):
    model = PointClaim
    extra = 0
    can_delete = False
    fields = ["company", "status", "title_doc_kind", "title_doc_scan", "note", "created_at"]
    readonly_fields = fields
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False


class PointCorrectionInline(admin.TabularInline):
    model = PointCorrection
    extra = 0
    can_delete = False
    fields = ["company", "text", "status", "reply", "created_at"]
    readonly_fields = ["company", "text", "created_at"]

    def has_add_permission(self, request, obj=None):
        return False


class PointQueueFlowInline(admin.StackedInline):
    """Два потоки черги: «Приймання» й «Відвантаження» — свій графік, машин на годину, режим, запис."""

    model = PointQueueSettings
    extra = 0
    max_num = 2
    fields = [("side", "queue_mode", "queue_required"), ("throughput_per_hour", "late_tolerance_min"), "schedule",
              ("paused_at", "pause_reason")]
    verbose_name = "потік черги"
    verbose_name_plural = "черга: приймання й відвантаження"


@admin.register(Point)
class PointAdmin(admin.ModelAdmin):
    list_display = ["name", "verification", "company", "settlement", "kind", "use", "is_active"]
    list_filter = ["verification", "use", "kind", "queue_flows__queue_mode", "has_scales", "is_active",
                   ("company", admin.EmptyFieldListFilter), "settlement__is_demo"]
    search_fields = ["name", "address", "street", "settlement__name", "company__name", "contact_name"]
    autocomplete_fields = ["company", "added_by", "settlement"]
    readonly_fields = ["address", "created_by", "verified_at", "verified_by", "created_at", "updated_at"]
    inlines = [PointQueueFlowInline, PointLinkInline, PointClaimInline, PointCorrectionInline]
    actions = ["mark_verified", "mark_unverified"]
    fieldsets = [
        (None, {"fields": ["name", ("kind", "use"), "is_active"]}),
        ("Власник і хто додав", {"fields": [("company", "added_by"), "created_by"]}),
        ("Офіційна адреса й мітка", {"fields": [
            "settlement", ("street", "building"), "address", ("lat", "lng"), "entrance_note",
        ]}),
        ("Перевірка оператором", {"fields": [
            "verification", ("verified_at", "verified_by"), "verification_note", ("title_doc_kind", "title_doc_scan"),
        ], "description": "Перевірте адресу за документом права власності чи оренди, мітку на карті "
                          "й контакт (зателефонувати)."}),
        ("Робота точки", {"fields": [
            "schedule", "hours", "ramps", ("has_scales", "scales_max_t"),
        ]}),
        ("Контакт", {"fields": [("contact_name", "contact_phone")]}),
        ("Службове", {"fields": [("created_at", "updated_at")], "classes": ["collapse"]}),
    ]

    class Media:
        css = {"all": [LEAFLET_CSS]}
        js = [LEAFLET_JS, "points/point_map.js"]

    def save_model(self, request, obj, form, change):
        if obj.verification == Point.Verification.VERIFIED and (not change or "verification" in form.changed_data):
            obj.verified_at, obj.verified_by = timezone.now(), request.user
        elif obj.verification == Point.Verification.UNVERIFIED:
            obj.verified_at = obj.verified_by = None
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description="Позначити перевіреними")
    def mark_verified(self, request, queryset):
        for p in queryset.exclude(verification=Point.Verification.VERIFIED):
            services.verify(p, request.user)
        self.message_user(request, "Точки позначено перевіреними.")

    @admin.action(description="Зняти позначку «перевірено»")
    def mark_unverified(self, request, queryset):
        queryset.update(verification=Point.Verification.UNVERIFIED, verified_at=None, verified_by=None)
        self.message_user(request, "Позначку «перевірено» знято.")

    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        cl = getattr(response, "context_data", {}).get("cl")
        if cl is not None:
            response.context_data["points_map_data"] = [
                {
                    "name": p.name,
                    "company": str(p.company) if p.company_id else "власник не вказаний",
                    "use": p.use,
                    "use_label": p.get_use_display(),
                    "lat": float(p.lat),
                    "lng": float(p.lng),
                    "url": reverse("admin:points_point_change", args=[p.pk]),
                }
                for p in cl.queryset.select_related("company")
            ]
        return response


@admin.register(PointClaim)
class PointClaimAdmin(admin.ModelAdmin):
    list_display = ["point", "company", "status", "title_doc_kind", "created_at", "decided_at"]
    list_filter = ["status"]
    search_fields = ["point__name", "company__name", "company__code"]
    readonly_fields = ["point", "company", "requested_by", "title_doc_kind", "title_doc_scan", "note", "status",
                       "decided_by", "decided_at", "created_at"]
    fields = ["point", "company", "requested_by", ("title_doc_kind", "title_doc_scan"), "note", "status",
              "decision_note", ("decided_by", "decided_at"), "created_at"]
    actions = ["approve", "reject"]

    def has_add_permission(self, request):
        return False

    def _decide(self, request, queryset, fn, done):
        n = 0
        for claim in queryset.filter(status=PointClaim.Status.PENDING).select_related("point", "company"):
            try:
                fn(claim, request.user, claim.decision_note)
                n += 1
            except ValidationError as e:
                self.message_user(request, f"{claim}: {'; '.join(e.messages)}", messages.ERROR)
        self.message_user(request, f"{done}: {n}.")

    @admin.action(description="Підтвердити: записати компанію власником")
    def approve(self, request, queryset):
        self._decide(request, queryset, services.approve_claim, "Підтверджено")

    @admin.action(description="Відхилити")
    def reject(self, request, queryset):
        self._decide(request, queryset, services.reject_claim, "Відхилено")


@admin.register(PointCorrection)
class PointCorrectionAdmin(admin.ModelAdmin):
    list_display = ["point", "company", "status", "short_text", "created_at"]
    list_filter = ["status"]
    search_fields = ["point__name", "text", "company__name"]
    readonly_fields = ["point", "company", "author", "text", "resolved_by", "resolved_at", "created_at"]
    fields = ["point", "company", "author", "text", "status", "reply", ("resolved_by", "resolved_at"), "created_at"]

    def has_add_permission(self, request):
        return False

    @admin.display(description="що виправити")
    def short_text(self, obj):
        return obj.text[:80]

    def save_model(self, request, obj, form, change):
        if "status" in form.changed_data and obj.status != PointCorrection.Status.OPEN:
            obj.resolved_by, obj.resolved_at = request.user, timezone.now()
        super().save_model(request, obj, form, change)


@admin.register(Territory)
class TerritoryAdmin(admin.ModelAdmin):
    list_display = ["name", "category", "code", "parent", "lat", "lng", "coords_source", "is_demo"]
    list_filter = ["category", "level", "coords_source", "is_demo"]
    search_fields = ["name", "code"]
    readonly_fields = ["level"]
    autocomplete_fields = ["parent"]
    list_select_related = ["parent"]
