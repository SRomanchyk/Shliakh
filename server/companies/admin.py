from django.contrib import admin

from .models import Company, Membership


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["user"]
    fields = ["user", "position", "is_admin", "is_active"]


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ["__str__", "code", "roles_display", "accreditation", "phone"]
    list_filter = ["is_customer", "is_carrier", "is_shipper", "is_consignee", "accreditation", "legal_form"]
    search_fields = ["name", "code", "legal_address"]
    inlines = [MembershipInline]
    fieldsets = [
        ("Реквізити", {"fields": ["legal_form", "name", "code", ("is_vat_payer", "vat_number"), "legal_address"]}),
        ("Контакти й банк", {"fields": [("phone", "email"), "iban", "bank_name"]}),
        ("Ролі на платформі", {"fields": [("is_customer", "is_carrier", "is_shipper", "is_consignee")]}),
        ("Акредитація", {"fields": ["accreditation"]}),
    ]

    @admin.display(description="ролі")
    def roles_display(self, obj):
        return ", ".join(obj.roles)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "company", "position", "is_admin", "is_active"]
    list_filter = ["position", "is_admin", "is_active"]
    search_fields = ["user__email", "user__last_name", "company__name", "company__code"]
    autocomplete_fields = ["user", "company"]
