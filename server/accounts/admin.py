from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm
from django.core.exceptions import ValidationError

from companies.admin import BlockForm
from companies.models import Membership

from . import services
from .models import User


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["company"]
    fields = ["company", "position", "is_admin", "can_sign", "is_active"]
    max_num = 1  # одна людина — одна компанія (рішення 28.12.2026)
    verbose_name = "місце роботи"
    verbose_name_plural = "компанія користувача (лише одна)"


class UserBlockForm(BlockForm, UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"

    def clean(self):
        data = super().clean()
        if self.block_changed() and data.get("block") and self.instance.pk == getattr(self, "operator_id", None):
            self.add_error("block", "Не можна заблокувати власний обліковий запис.")
        return data


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = UserBlockForm
    inlines = [MembershipInline]
    ordering = ("email",)
    list_display = ("email", "last_name", "first_name", "phone", "is_staff", "is_active", "email_verified",
                    "blocked_display")
    list_filter = (("blocked_at", admin.EmptyFieldListFilter), "email_verified", "is_staff", "is_superuser", "is_active", "groups")
    search_fields = ("email", "last_name", "first_name", "phone")
    readonly_fields = ("email_verified", "blocked_at", "blocked_by", "block_reason")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Особисті дані", {"fields": ("last_name", "first_name", "middle_name", "phone")}),
        ("Пошта", {
            "fields": ("email_verified",),
            "description": "Пошту підтверджує лише сама людина посиланням із листа; оператор позначку "
                           "не змінює (рішення Сергія 28.12.2026). Поки пошту не підтверджено, "
                           "компанію не можна акредитувати.",
        }),
        ("Блокування", {
            "fields": (("block", "blocked_at", "blocked_by"), "block_reason", "block_note"),
            "description": "Заблокований користувач не може ввійти ні в кабінет, ні в адмінку; "
                           "відкриті сесії перестають діяти. Розблокування повертає вхід.",
        }),
        ("Права", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Дати", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),
    )

    @admin.display(description="блокування", ordering="blocked_at")
    def blocked_display(self, obj):
        return "заблоковано" if obj.blocked_at else "—"

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if obj is not None:
            form.operator_id = request.user.pk
        return form

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change and hasattr(form, "block_changed") and form.block_changed():
            note = form.cleaned_data["block_note"]
            try:
                if form.cleaned_data["block"]:
                    services.block_user(obj, note, request.user)
                else:
                    services.unblock_user(obj, note, request.user)
            except ValidationError as e:
                self.message_user(request, " ".join(e.messages), messages.ERROR)
