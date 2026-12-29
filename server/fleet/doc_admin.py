"""Адмінка оператора: документи ТЗ (рішення 28.12.2026, «Документи на ТЗ»; розрив 11).

- «⚑ Черга оператора: потребує уваги» — одна сторінка: скарги на документи ТЗ, скарги складів «машина не
  відповідає ТТН», автоматичні позначки, документи ТЗ і компаній на перевірці, спори в оператора, нові
  сповіщення оператору.
- Позначки й скарги: рішення «підтверджено / відхилено / заблокувати ТЗ» з коментарем (fleet/doc_checks.py).
- Тягач, причіп, водій: «документи перевірено», блокування й розблокування, історія позначок і скарг.
"""

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from companies.models import Company

from . import doc_checks, transfer
from .models import AttentionQueue, Decision, Driver, FleetComplaint, FleetFlag, Tractor, Trailer


def _change_url(obj) -> str:
    return reverse(f"admin:{obj._meta.app_label}_{obj._meta.model_name}_change", args=[obj.pk])


def _subject_link(item):
    obj = item.subject
    return format_html('<a href="{}">{}</a>', _change_url(obj), item.subject_label) if obj else "—"


# --- Тягач, причіп, водій: перевірка документів і блокування -------------------------------------------

class DocReviewForm(forms.ModelForm):
    operator_action = forms.ChoiceField(
        label="Дія оператора", required=False,
        choices=[("", "—"), ("verify", "Документи перевірено (скани звірено з даними)"),
                 ("block", "Заблокувати (вкажіть причину вище)"), ("unblock", "Розблокувати")],
        help_text="Заблокований не призначається на нові рейси; рейси, що вже в дорозі, довозить. "
                  "Перевізник отримає сповіщення.",
    )

    def clean(self):
        data = super().clean()
        if data.get("operator_action") == "block" and not (data.get("blocked_reason") or "").strip():
            raise ValidationError({"blocked_reason": "Вкажіть причину блокування — її побачить перевізник."})
        return data


class VehicleReviewForm(DocReviewForm):
    """Тягач і причіп: ще й продаж машини — архівувати чи передати новому власнику (fleet/transfer.py)."""

    operator_action = forms.ChoiceField(
        label="Дія оператора", required=False,
        choices=[*DocReviewForm.base_fields["operator_action"].choices,
                 ("archive", "Архівувати: машину продано (номер і VIN звільняться)"),
                 ("transfer", "Передати новому власнику (архівувати й внести йому)")],
        help_text=DocReviewForm.base_fields["operator_action"].help_text
        + " Архівування й передача — на звернення нового власника: історія рейсів лишається, "
          "старий запис більше не працює.",
    )
    archive_reason = forms.CharField(
        label="Причина архівування / передачі", required=False, max_length=300,
        help_text="Напр. «продано, договір купівлі-продажу № 12 від 05.01.2027». Побачить старий власник.",
    )
    transfer_to = forms.ModelChoiceField(
        label="Новий власник (для передачі)", required=False,
        queryset=Company.objects.filter(is_carrier=True).order_by("name"),
    )

    def clean(self):
        data = super().clean()
        action = data.get("operator_action")
        if action in ("archive", "transfer"):
            if self.instance.pk is None:
                raise ValidationError("Архівувати можна лише збережений запис.")
            if self.instance.archived_at:
                raise ValidationError("Запис уже архівовано.")
            if not (data.get("archive_reason") or "").strip():
                raise ValidationError({"archive_reason": "Вкажіть причину — її побачить старий власник."})
            busy = [t.ttn_number for t in transfer.busy_trips(self.instance)]
            if busy:
                raise ValidationError(f"Машину призначено на незавершені рейси (ТТН {', '.join(busy)}): перевізник "
                                      "має довезти їх або переназначити — тоді архівуйте.")
        if action == "transfer":
            target = data.get("transfer_to")
            if target is None:
                raise ValidationError({"transfer_to": "Оберіть нового власника."})
            if target.pk == self.instance.carrier_id:
                raise ValidationError({"transfer_to": "Це той самий перевізник."})
        return data


class DocStateFilter(admin.SimpleListFilter):
    title = "документи"
    parameter_name = "docs"

    def lookups(self, request, model_admin):
        return [("pending", "не перевірено оператором"), ("verified", "перевірено"), ("blocked", "заблоковано"),
                ("flags", "є відкриті позначки")]

    def queryset(self, request, qs):
        field = qs.model._meta.model_name
        if self.value() == "pending":
            return qs.filter(docs_verified_at__isnull=True, is_active=True)
        if self.value() == "verified":
            return qs.filter(docs_verified_at__isnull=False)
        if self.value() == "blocked":
            return qs.filter(blocked_at__isnull=False)
        if self.value() == "flags":
            ids = FleetFlag.objects.filter(resolved_at__isnull=True, **{f"{field}__isnull": False}) \
                .exclude(level=FleetFlag.Level.INFO).values_list(field, flat=True)
            return qs.filter(pk__in=ids)
        return qs


class DocReviewAdminMixin:
    form = DocReviewForm
    doc_filters = [DocStateFilter]
    doc_fieldset = ("Перевірка документів оператором", {"fields": [
        "docs_state_detail", "ai_status", "docs_verified_at", "docs_verified_by", "blocked_at", "blocked_reason",
        "operator_action",
    ]})
    readonly_fields = ["docs_state_detail", "ai_status", "docs_verified_at", "docs_verified_by", "blocked_at"]
    actions = ["action_verify", "action_unblock"]

    @admin.display(description="документи")
    def docs_state(self, obj):
        return doc_checks.public_status(obj)["label"]

    @admin.display(description="що бачать замовники")
    def docs_state_detail(self, obj):
        if not obj.pk:
            return "—"
        return doc_checks.public_status(obj)["label"] + " (скани бачать лише перевізник і оператор)"

    @admin.display(description="ШІ-перевірка сканів")
    def ai_status(self, obj):
        return doc_checks.scan_status_text()

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        action = form.cleaned_data.get("operator_action")
        if action == "verify":
            doc_checks.verify_docs(obj, request.user)
        elif action == "block":
            reason = obj.blocked_reason
            obj.blocked_reason = ""
            doc_checks.block(obj, reason, request.user)
        elif action == "unblock":
            doc_checks.unblock(obj, request.user)

    @admin.action(description="Документи перевірено (скани звірено з даними)")
    def action_verify(self, request, qs):
        for obj in qs:
            doc_checks.verify_docs(obj, request.user)
        self.message_user(request, f"Позначено перевіреними: {qs.count()}.", messages.SUCCESS)

    @admin.action(description="Розблокувати")
    def action_unblock(self, request, qs):
        n = 0
        for obj in qs.filter(blocked_at__isnull=False):
            doc_checks.unblock(obj, request.user)
            n += 1
        self.message_user(request, f"Розблоковано: {n}.", messages.SUCCESS)


class VehicleReviewAdminMixin(DocReviewAdminMixin):
    """Тягач і причіп: перевірка документів, блокування, а також архівування й передача після продажу."""

    form = VehicleReviewForm
    doc_filters = [DocStateFilter, ("archived_at", admin.EmptyFieldListFilter)]
    doc_fieldset = ("Перевірка документів оператором", {"fields": [
        *DocReviewAdminMixin.doc_fieldset[1]["fields"][:-1], "archive_state", "operator_action", "archive_reason",
        "transfer_to",
    ]})
    readonly_fields = [*DocReviewAdminMixin.readonly_fields, "archive_state"]

    @admin.display(description="продаж / архів")
    def archive_state(self, obj):
        if not obj or not obj.archived_at:
            return "—"
        who = f", {obj.archived_by}" if obj.archived_by else ""
        text = f"Архівовано {timezone.localtime(obj.archived_at):%d.%m.%Y %H:%M}{who}: {obj.archived_reason}"
        if obj.transferred_to_id:
            return format_html('{} · передано в <a href="{}">новий запис ({})</a>', text,
                               _change_url(obj.transferred_to), obj.transferred_to.carrier)
        return text

    def save_model(self, request, obj, form, change):
        action = form.cleaned_data.get("operator_action")
        if action not in ("archive", "transfer"):
            return super().save_model(request, obj, form, change)
        admin.ModelAdmin.save_model(self, request, obj, form, change)
        new = transfer.archive(obj, form.cleaned_data.get("archive_reason"), request.user,
                               new_carrier=form.cleaned_data.get("transfer_to") if action == "transfer" else None)
        obj.refresh_from_db()
        if new is not None:
            self.message_user(request, format_html(
                'Запис архівовано, машину передано: <a href="{}">{} у {}</a>. Новий власник отримав сповіщення.',
                _change_url(new), new, new.carrier), messages.SUCCESS)
        else:
            self.message_user(request, "Запис архівовано: номер і VIN вільні для нового власника.", messages.SUCCESS)


class _ReadOnlyInline(admin.TabularInline):
    extra = 0
    max_num = 0
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


def doc_inlines(field: str) -> list:
    """Історія позначок і скарг на сторінці тягача, причепа чи водія."""
    flag = type(f"FleetFlag{field.capitalize()}Inline", (_ReadOnlyInline,), {
        "model": FleetFlag, "fk_name": field, "verbose_name_plural": "Документи: автоматичні позначки",
        "fields": ["code", "level", "text", "decision", "created_at", "resolved_at"],
        "readonly_fields": ["code", "level", "text", "decision", "created_at", "resolved_at"],
    })
    complaint = type(f"FleetComplaint{field.capitalize()}Inline", (_ReadOnlyInline,), {
        "model": FleetComplaint, "fk_name": field, "verbose_name_plural": "Документи: скарги на невідповідність",
        "fields": ["created_at", "company", "reason", "state", "carrier_reply"],
        "readonly_fields": ["created_at", "company", "reason", "state", "carrier_reply"],
    })
    return [flag, complaint]


# --- Позначки й скарги: рішення оператора ---------------------------------------------------------------

DECISION_HELP = ("«Відхилено» й «заблокувати» — з коментарем: його побачать перевізник і (для скарги) автор. "
                 "Блокування: ТЗ не призначається на нові рейси; рейси, що вже в дорозі, довозить.")


class FlagDecisionForm(forms.ModelForm):
    class Meta:
        model = FleetFlag
        fields = ["decision", "decision_note"]

    def clean(self):
        data = super().clean()
        if data.get("decision") in (Decision.REJECTED, Decision.BLOCKED) and not (data.get("decision_note") or "").strip():
            raise ValidationError({"decision_note": "Напишіть коментар до рішення."})
        return data


@admin.register(FleetFlag)
class FleetFlagAdmin(admin.ModelAdmin):
    form = FlagDecisionForm
    list_display = ["created_at", "subject_view", "carrier", "code", "level", "decision", "resolved_at"]
    list_filter = [("resolved_at", admin.EmptyFieldListFilter), "level", "code", "decision"]
    search_fields = ["tractor__plate", "trailer__plate", "driver__last_name", "carrier__name", "text"]
    list_select_related = ["carrier", "tractor", "trailer", "driver"]
    readonly_fields = ["subject_view", "carrier", "code", "level", "text", "carrier_text", "created_at", "checked_at",
                       "resolved_at", "decided_at", "decided_by"]
    fieldsets = [
        (None, {"fields": ["subject_view", "carrier", "code", "level", "text", "carrier_text", "created_at",
                           "checked_at", "resolved_at"]}),
        ("Рішення оператора", {"fields": ["decision", "decision_note", "decided_at", "decided_by"],
                               "description": DECISION_HELP}),
    ]

    @admin.display(description="запис")
    def subject_view(self, obj):
        return _subject_link(obj)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if "decision" in form.changed_data or "decision_note" in form.changed_data:
            if obj.decision:
                doc_checks.decide_flag(obj, obj.decision, obj.decision_note, request.user)
                return
        super().save_model(request, obj, form, change)


class ComplaintDecisionForm(forms.ModelForm):
    decision = forms.ChoiceField(label="рішення оператора", required=False,
                                 choices=[("", "— ще не вирішено —"), *Decision.choices])

    class Meta:
        model = FleetComplaint
        fields = ["decision_note"]

    def clean(self):
        data = super().clean()
        if data.get("decision") and not self.instance.is_active:
            raise ValidationError("Рішення за цією скаргою вже ухвалено.")
        if data.get("decision") in (Decision.REJECTED, Decision.BLOCKED) and not (data.get("decision_note") or "").strip():
            raise ValidationError({"decision_note": "Напишіть коментар до рішення."})
        return data


@admin.register(FleetComplaint)
class FleetComplaintAdmin(admin.ModelAdmin):
    """Скарги на документи ТЗ. Оператор бачить автора; перевізник у кабінеті — ні."""

    form = ComplaintDecisionForm
    list_display = ["created_at", "subject_view", "carrier", "reason", "company", "role", "state", "replied_at"]
    list_filter = ["state", "reason", "role"]
    search_fields = ["tractor__plate", "trailer__plate", "driver__last_name", "carrier__name", "company__name", "note"]
    list_select_related = ["carrier", "company", "tractor", "trailer", "driver"]
    readonly_fields = ["subject_view", "carrier", "trip", "company", "role", "created_by", "created_at", "reason",
                       "note", "photo_view", "carrier_reply", "replied_at", "replied_by", "state", "decided_at",
                       "decided_by"]
    fieldsets = [
        ("Скарга", {"fields": ["subject_view", "carrier", "trip", "reason", "note", "photo_view", "company", "role",
                               "created_by", "created_at"]}),
        ("Відповідь перевізника", {"fields": ["carrier_reply", "replied_at", "replied_by"]}),
        ("Рішення оператора", {"fields": ["state", "decision", "decision_note", "decided_at", "decided_by"],
                               "description": DECISION_HELP}),
    ]

    @admin.display(description="запис")
    def subject_view(self, obj):
        return _subject_link(obj)

    @admin.display(description="фото")
    def photo_view(self, obj):
        return format_html('<a href="{}" target="_blank">відкрити</a>', obj.photo.url) if obj.photo else "—"

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        decision = form.cleaned_data.get("decision")
        if decision:
            doc_checks.decide_complaint(obj, decision, obj.decision_note, request.user)
        else:
            super().save_model(request, obj, form, change)


# --- Черга оператора ------------------------------------------------------------------------------------

LIMIT = 50


@admin.register(AttentionQueue)
class AttentionQueueAdmin(admin.ModelAdmin):
    """Одна сторінка з усім, що чекає оператора. Лише показує й веде до записів — рішення ухвалюються там."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from companies.models import CompanyDocument
        from notifications.models import OperatorAlert
        from trips.models import Dispute, SiteReport

        complaints = FleetComplaint.objects.filter(state__in=FleetComplaint.ACTIVE) \
            .select_related("carrier", "company", "tractor", "trailer", "driver").order_by("created_at")
        flags = FleetFlag.objects.filter(resolved_at__isnull=True, decision="") \
            .exclude(level=FleetFlag.Level.INFO).select_related("carrier", "tractor", "trailer", "driver") \
            .order_by("-level", "created_at")
        site_reports = SiteReport.objects.filter(kind=SiteReport.Kind.MISMATCH, reviewed_at__isnull=True) \
            .select_related("trip", "company").order_by("created_at")
        scans = Q(reg_cert_scan__gt="") | Q(ownership_scan__gt="")
        pending = [*Tractor.objects.filter(scans, is_active=True, docs_verified_at__isnull=True).select_related("carrier")[:LIMIT],
                   *Trailer.objects.filter(scans, is_active=True, docs_verified_at__isnull=True).select_related("carrier")[:LIMIT],
                   *Driver.objects.filter(license_scan__gt="", is_active=True, docs_verified_at__isnull=True)
                   .select_related("carrier")[:LIMIT]]
        disputes = Dispute.objects.filter(state__in=[Dispute.State.ESCALATED, Dispute.State.REVIEW]) \
            .select_related("trip").order_by("escalated_at", "created_at")
        company_docs = CompanyDocument.objects.filter(status=CompanyDocument.Status.PENDING) \
            .select_related("company").order_by("uploaded_at")
        alerts = OperatorAlert.objects.filter(seen_at__isnull=True)

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Черга оператора: потребує уваги",
            "complaints": [(c, _change_url(c)) for c in complaints[:LIMIT]],
            "complaints_count": complaints.count(),
            "flags": [(f, _change_url(f), _change_url(f.subject)) for f in flags[:LIMIT]],
            "flags_count": flags.count(),
            "site_reports": [(r, _change_url(r)) for r in site_reports[:LIMIT]],
            "site_reports_count": site_reports.count(),
            "pending": [(o, o._meta.verbose_name, _change_url(o)) for o in pending],
            "disputes": [(d, _change_url(d)) for d in disputes[:LIMIT]],
            "company_docs": [(d, _change_url(d)) for d in company_docs[:LIMIT]],
            "alerts_count": alerts.count(),
            "alerts_url": reverse("admin:notifications_operatoralert_changelist") + "?seen_at__isnull=True",
            "ai_status": doc_checks.scan_status_text(),
        }
        return TemplateResponse(request, "admin/fleet/attention_queue.html", context)
