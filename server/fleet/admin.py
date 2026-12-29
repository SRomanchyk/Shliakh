from django.contrib import admin
from django.utils.timezone import localdate

from .doc_admin import DocReviewAdminMixin, VehicleReviewAdminMixin, doc_inlines
from .models import (
    BodyType, Driver, DriverAccess, DriverAssignment, LicenseCategory, Tractor, Trailer, TrailerCoupling,
)

VEHICLE_FIELDSETS = [
    ("Свідоцтво про реєстрацію", {"fields": ["reg_cert_number", "reg_cert_scan"]}),
    ("Право власності або користування", {
        "fields": ["ownership", "ownership_doc", "ownership_valid_to", "ownership_scan"],
    }),
]


class DriverAssignmentInline(admin.TabularInline):
    model = DriverAssignment
    extra = 0
    fields = ["driver", "date_from", "date_to", "note"]
    autocomplete_fields = ["driver"]
    verbose_name_plural = "Водії на цьому тягачі (історія)"


class TrailerCouplingInline(admin.TabularInline):
    model = TrailerCoupling
    extra = 0
    fields = ["trailer", "date_from", "date_to", "note"]
    autocomplete_fields = ["trailer"]
    verbose_name_plural = "Причепи на цьому тягачі (історія)"


@admin.register(Tractor)
class TractorAdmin(VehicleReviewAdminMixin, admin.ModelAdmin):
    list_display = ["plate", "make_model", "carrier", "current_driver", "current_trailer", "ownership", "is_active",
                    "docs_state"]
    list_filter = ["carrier", "ownership", "is_active", *VehicleReviewAdminMixin.doc_filters]
    search_fields = ["plate", "vin", "make_model", "reg_cert_number"]
    autocomplete_fields = ["carrier"]
    inlines = [DriverAssignmentInline, TrailerCouplingInline, *doc_inlines("tractor")]
    fieldsets = [
        (None, {"fields": ["carrier", "make_model", "plate", "vin", "year", "is_active"]}),
        *VEHICLE_FIELDSETS,
        VehicleReviewAdminMixin.doc_fieldset,
    ]

    @admin.display(description="водій сьогодні")
    def current_driver(self, obj):
        return obj.driver_on(localdate()) or "—"

    @admin.display(description="причіп сьогодні")
    def current_trailer(self, obj):
        return obj.trailer_on(localdate()) or "—"


@admin.register(Trailer)
class TrailerAdmin(VehicleReviewAdminMixin, admin.ModelAdmin):
    list_display = ["plate", "make_model", "body", "capacity_t", "carrier", "ownership", "is_active", "docs_state"]
    list_filter = ["carrier", "body", "kind", "ownership", "is_active", *VehicleReviewAdminMixin.doc_filters]
    search_fields = ["plate", "make_model", "reg_cert_number"]
    autocomplete_fields = ["carrier"]
    inlines = doc_inlines("trailer")
    fieldsets = [
        (None, {"fields": ["carrier", "make_model", "plate", "kind", "body",
                           ("capacity_t", "volume_m3"), "vin", "year", "is_active"]}),
        *VEHICLE_FIELDSETS,
        VehicleReviewAdminMixin.doc_fieldset,
    ]


@admin.register(Driver)
class DriverAdmin(DocReviewAdminMixin, admin.ModelAdmin):
    list_display = ["__str__", "carrier", "phone", "license_number", "license_categories", "license_valid_to", "is_active",
                    "docs_state"]
    list_filter = ["carrier", "is_active", *DocReviewAdminMixin.doc_filters]
    search_fields = ["last_name", "first_name", "phone", "license_number"]
    autocomplete_fields = ["carrier"]
    inlines = doc_inlines("driver")
    fieldsets = [
        (None, {"fields": ["carrier", ("last_name", "first_name", "middle_name"), "phone", "is_active"]}),
        ("Посвідчення водія", {"fields": ["license_number", "license_categories", "license_valid_to", "license_scan"]}),
        ("Медична довідка", {"fields": ["medical_valid_to"]}),
        DocReviewAdminMixin.doc_fieldset,
    ]


@admin.register(DriverAssignment)
class DriverAssignmentAdmin(admin.ModelAdmin):
    list_display = ["tractor", "driver", "date_from", "date_to", "note"]
    list_filter = ["tractor__carrier"]
    search_fields = ["tractor__plate", "driver__last_name"]
    autocomplete_fields = ["tractor", "driver"]
    date_hierarchy = "date_from"


@admin.register(TrailerCoupling)
class TrailerCouplingAdmin(admin.ModelAdmin):
    list_display = ["tractor", "trailer", "date_from", "date_to", "note"]
    list_filter = ["tractor__carrier", "trailer__body"]
    search_fields = ["tractor__plate", "trailer__plate"]
    autocomplete_fields = ["tractor", "trailer"]
    date_hierarchy = "date_from"


@admin.register(DriverAccess)
class DriverAccessAdmin(admin.ModelAdmin):
    """Посилання створює перевізник у кабінеті; оператор лише бачить і може відкликати."""

    list_display = ("driver", "is_active", "method", "created_at", "last_seen_at", "expires_at")
    list_filter = ("is_active", "method")
    search_fields = ("driver__last_name", "driver__carrier__name")
    readonly_fields = ("driver", "method", "created_at", "created_by", "last_seen_at", "expires_at")
    fields = ("driver", "is_active", "method", "created_at", "created_by", "last_seen_at", "expires_at")

    def has_add_permission(self, request):
        return False


class CatalogAdmin(admin.ModelAdmin):
    """Довідник оператора (ОП-4). Код після створення не змінюється й запис не видаляється:
    на код посилаються причепи, замовлення й водії. Замість видалення — зняти «активний»."""

    list_display = ["name", "code", "is_active", "sort_order"]
    list_editable = ["is_active", "sort_order"]
    list_filter = ["is_active"]
    search_fields = ["name", "code"]

    def get_readonly_fields(self, request, obj=None):
        return ["code"] if obj else []

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(BodyType)
class BodyTypeAdmin(CatalogAdmin):
    pass


@admin.register(LicenseCategory)
class LicenseCategoryAdmin(CatalogAdmin):
    pass
