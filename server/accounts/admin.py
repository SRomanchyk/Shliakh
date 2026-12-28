from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from companies.models import Membership

from .models import User


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["company"]
    fields = ["company", "position", "is_admin", "is_active"]
    max_num = 1  # одна людина — одна компанія (рішення 28.12.2026)
    verbose_name = "місце роботи"
    verbose_name_plural = "компанія користувача (лише одна)"


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    inlines = [MembershipInline]
    ordering = ("email",)
    list_display = ("email", "last_name", "first_name", "phone", "is_staff", "is_active")
    search_fields = ("email", "last_name", "first_name", "phone")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Особисті дані", {"fields": ("last_name", "first_name", "middle_name", "phone")}),
        ("Права", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Дати", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),
    )
