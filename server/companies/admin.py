from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from audit.models import AuditEntry
from integrations.registry_admin import RegistryCheckAdminMixin

from . import services
from .models import Company, CompanyDocument, Invitation, Membership


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["user"]
    fields = ["user", "position", "is_admin", "can_sign", "is_active"]


class DocumentInline(admin.TabularInline):
    model = CompanyDocument
    extra = 0
    fields = ["kind", "number", "valid_to", "file", "status", "review_note", "reviewed_at"]
    readonly_fields = fields
    show_change_link = True
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False  # документи завантажує компанія в кабінеті


class BlockForm(forms.ModelForm):
    """Блокування з обов'язковою причиною (ОП-2). Поля «Заблокувати» і «Причина» не з моделі:
    рішення проводить сервіс, який пише журнал. Спільна для компанії й користувача."""

    block = forms.BooleanField(label="Заблокувати", required=False)
    block_note = forms.CharField(
        label="Причина блокування або розблокування", required=False, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2, "cols": 80}),
        help_text="Обов'язково, якщо змінюєте стан. Причину блокування побачить сам учасник.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["block"].initial = bool(self.instance.pk and self.instance.blocked_at)

    def block_changed(self) -> bool:
        return self.cleaned_data.get("block", False) != bool(self.instance.pk and self.instance.blocked_at)

    def clean(self):
        data = super().clean()
        if self.block_changed() and not (data.get("block_note") or "").strip():
            what = "блокування" if data.get("block") else "розблокування"
            self.add_error("block_note", f"Вкажіть причину {what}.")
        return data


class CompanyAdminForm(BlockForm):
    class Meta:
        model = Company
        fields = "__all__"

    def clean(self):
        data = super().clean()
        level = data.get("accreditation")
        if self.instance.pk and level is not None:
            from accounts.services import require_verified_admin_email
            try:  # П-4: повідомлення біля поля, а не помилка сервера при збереженні
                require_verified_admin_email(self.instance, level)
            except ValidationError as e:
                self.add_error("accreditation", e.messages)
        return data


@admin.register(Company)
class CompanyAdmin(RegistryCheckAdminMixin, admin.ModelAdmin):
    form = CompanyAdminForm
    list_display = ["__str__", "code", "roles_display", "accreditation", "docs_pending", "blocked_display", "phone"]
    list_filter = [("blocked_at", admin.EmptyFieldListFilter), "is_customer", "is_carrier", "is_shipper",
                   "is_consignee", "accreditation", "legal_form"]
    search_fields = ["name", "code", "legal_address"]
    inlines = [DocumentInline, MembershipInline]
    readonly_fields = ["blocked_at", "blocked_by", "block_reason", "history", "registry_check"]
    fieldsets = [
        ("Реквізити", {"fields": ["legal_form", "name", "code", ("is_vat_payer", "vat_number"), "legal_address",
                                  "registry_check"]}),
        ("Контакти й банк", {"fields": [("phone", "email"), "iban", "bank_name"]}),
        ("Ролі на платформі", {"fields": [("is_customer", "is_carrier", "is_shipper", "is_consignee")]}),
        ("Серія ТТН (відправник)", {"fields": [("ttn_prefix", "ttn_start_number")]}),  # хвиля 5
        ("Акредитація", {
            "fields": ["accreditation"],
            "description": "Рівень 1 — реквізити звірено з ЄДР; рівень 2 — документи перевірено "
                           "(перевізнику: ліцензія й поліс відповідальності); рівень 3 — повна перевірка. "
                           "Зміна рівня записується в журнал.",
        }),
        ("Блокування", {
            "fields": [("block", "blocked_at", "blocked_by"), "block_reason", "block_note"],
            "description": "Заблокована компанія входить у кабінет, але лише переглядає: нічого не змінює, "
                           "не торгує, її замовлення зникають з ринку. Працівники бачать причину.",
        }),
        ("Історія", {"fields": ["history"], "classes": ["collapse"]}),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _pending=Count("documents", filter=Q(documents__status=CompanyDocument.Status.PENDING)),
        )

    @admin.display(description="ролі")
    def roles_display(self, obj):
        return ", ".join(obj.roles)

    @admin.display(description="на перевірці", ordering="_pending")
    def docs_pending(self, obj):
        return obj._pending or "—"

    @admin.display(description="блокування", ordering="blocked_at")
    def blocked_display(self, obj):
        return "заблоковано" if obj.blocked_at else "—"

    HISTORY_ROWS = 30

    @admin.display(description="журнал дій щодо компанії")
    def history(self, obj):
        """Останні записи журналу (ОП-5) про цю компанію і посилання на повний список."""
        if not obj.pk:
            return "—"
        entries = AuditEntry.objects.filter(company=obj).select_related("user")[: self.HISTORY_ROWS]
        link = reverse("admin:audit_auditentry_changelist") + f"?company__id__exact={obj.pk}"
        rows = format_html_join(
            "", "<tr><td style='white-space:nowrap'>{}</td><td>{}</td><td>{}</td></tr>",
            ((f"{e.at:%d.%m.%Y %H:%M}", e.user or "система", e.message) for e in entries),
        )
        return format_html(
            "<table><thead><tr><th>коли</th><th>хто</th><th>що сталося</th></tr></thead><tbody>{}</tbody></table>"
            "<p><a href='{}'>Увесь журнал компанії →</a></p>",
            rows or mark_safe("<tr><td colspan='3'>Записів ще немає.</td></tr>"), link,
        )

    def save_model(self, request, obj, form, change):
        if change and "accreditation" in form.changed_data:
            new = obj.accreditation
            obj.accreditation = Company.objects.get(pk=obj.pk).accreditation
            super().save_model(request, obj, form, change)
            services.set_accreditation(obj, new, request.user, "рішення оператора")
        else:
            super().save_model(request, obj, form, change)
        if form.block_changed():
            note = form.cleaned_data["block_note"]
            try:
                if form.cleaned_data["block"]:
                    services.block_company(obj, note, request.user)
                else:
                    services.unblock_company(obj, note, request.user)
            except ValidationError as e:  # форма вже перевірила причину; про всяк випадок
                self.message_user(request, " ".join(e.messages), messages.ERROR)


class ReviewForm(forms.ModelForm):
    class Meta:
        model = CompanyDocument
        fields = ["status", "review_note"]

    def clean(self):
        data = super().clean()
        if data.get("status") == CompanyDocument.Status.REJECTED and not (data.get("review_note") or "").strip():
            self.add_error("review_note", "Напишіть, чому документ відхилено: компанія побачить цей коментар.")
        if data.get("status") == CompanyDocument.Status.PENDING and self.instance.status != CompanyDocument.Status.PENDING:
            self.add_error("status", "Рішення вже ухвалено; щоб переглянути, компанія завантажує документ знову.")
        return data


@admin.register(CompanyDocument)
class CompanyDocumentAdmin(admin.ModelAdmin):
    """Черга документів на перевірку (ОП-1). За замовчуванням показує ті, що чекають рішення."""

    list_display = ["company", "kind", "number", "valid_to", "uploaded_at", "status", "reviewed_by"]
    list_filter = ["status", "kind"]
    search_fields = ["company__name", "company__code", "number"]
    list_select_related = ["company", "reviewed_by"]
    form = ReviewForm
    actions = ["approve"]
    fields = ["company", "kind", "number", "valid_to", "file", "uploaded_by", "uploaded_at",
              "status", "review_note", "reviewed_by", "reviewed_at"]
    readonly_fields = ["company", "kind", "number", "valid_to", "file", "uploaded_by", "uploaded_at",
                       "reviewed_by", "reviewed_at"]

    def has_add_permission(self, request):
        return False

    def changelist_view(self, request, extra_context=None):
        # Відкриваємо чергу: лише документи «На перевірці», якщо фільтр не вибрано
        if not request.GET and not request.POST:
            q = request.GET.copy()
            q["status__exact"] = CompanyDocument.Status.PENDING
            request.GET = q
            request.META["QUERY_STRING"] = q.urlencode()
        return super().changelist_view(request, extra_context)

    def save_model(self, request, obj, form, change):
        if "status" in form.changed_data or "review_note" in form.changed_data:
            status, note = obj.status, obj.review_note
            obj.refresh_from_db()
            if status != CompanyDocument.Status.PENDING:
                services.review_document(obj, status, request.user, note)

    @admin.action(description="Прийняти вибрані документи (перевірено)")
    def approve(self, request, queryset):
        n = 0
        for doc in queryset.filter(status=CompanyDocument.Status.PENDING):
            services.review_document(doc, CompanyDocument.Status.APPROVED, request.user)
            n += 1
        self.message_user(request, f"Перевірено документів: {n}. Не забудьте підняти рівень акредитації компанії.")


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "company", "position", "is_admin", "can_sign", "is_active"]
    list_filter = ["position", "is_admin", "is_active"]
    search_fields = ["user__email", "user__last_name", "company__name", "company__code"]
    autocomplete_fields = ["user", "company"]


@admin.register(Invitation)
class InvitationAdmin(admin.ModelAdmin):
    """Запрошення колег (С-2): надсилає адміністратор компанії з кабінету; тут — лише перегляд."""

    list_display = ["email", "company", "position", "invited_by", "created_at", "expires_at", "status_display"]
    list_filter = ["position"]
    search_fields = ["email", "company__name", "company__code"]
    list_select_related = ["company", "invited_by"]
    fields = ["email", "company", "position", "invited_by", "created_at", "expires_at", "accepted_at", "revoked_at"]
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    @admin.display(description="стан")
    def status_display(self, obj):
        return obj.status_display
