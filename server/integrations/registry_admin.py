"""Адмінка: «Перевірити в ЄДР» на картці компанії (лише для оператора).

Перевірка запускається лише кнопкою (кожен запит до сервісу платний) і нічого не зберігає:
оператор бачить, що повернув реєстр, порівнює з реквізитами й вирішує сам.
"""

from dataclasses import asdict

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from . import registry

# Що з реєстру порівнюємо з картки компанії: (поле CompanyInfo, підпис, поле Company або None)
COMPARE = [
    ("legal_form_code", "форма власності", "legal_form"),
    ("name", "назва", "name"),
    ("short_name", "скорочене найменування", None),
    ("full_name", "повне найменування", None),
    ("address", "юридична адреса", "legal_address"),
    ("director", "керівник", None),
    ("kved", "основний КВЕД", None),
]


class RegistryCheckAdminMixin:
    """Домішка до CompanyAdmin: поле-кнопка ``registry_check`` і сторінка результату."""

    def get_urls(self):
        info = self.model._meta.app_label, self.model._meta.model_name
        own = [path("<int:pk>/registry-check/", self.admin_site.admin_view(self.registry_check_view),
                    name="%s_%s_registry_check" % info)]
        return own + super().get_urls()

    def registry_check(self, obj):
        if not obj or not obj.pk:
            return "—"
        info = self.model._meta.app_label, self.model._meta.model_name
        url = reverse("admin:%s_%s_registry_check" % info, args=[obj.pk])
        return format_html(
            "<a class='button' href='{}'>Перевірити в ЄДР</a> "
            "<span class='help'>Запит до реєстру: стан, керівник, санкції й ризики. Нічого не зберігає.</span>",
            url,
        )

    registry_check.short_description = "реєстр ЄДР"

    def registry_check_view(self, request, pk):
        if not request.user.is_staff:
            raise PermissionDenied
        company = get_object_or_404(self.model, pk=pk)
        if not self.has_view_permission(request, company):
            raise PermissionDenied
        lookup = registry.lookup_company(company.code)
        risks = registry.check_company_risks(company.code)
        info = lookup.company
        rows = []
        if info:
            data = asdict(info)
            for key, label, own_field in COMPARE:
                ours = getattr(company, own_field) if own_field else None
                theirs = data.get(key, "")
                if key == "kved" and data.get("kved_name"):
                    theirs = f"{theirs} {data['kved_name']}".strip()
                differs = own_field is not None and bool(theirs) and \
                    " ".join(str(ours).upper().split()) != " ".join(theirs.upper().split())
                rows.append({"label": label, "theirs": theirs or "—", "ours": ours, "differs": differs,
                             "compare": own_field is not None})
        opts = self.model._meta
        context = {
            **self.admin_site.each_context(request),
            "opts": opts,
            "title": f"Перевірка в ЄДР: {company}",
            "company": company,
            "change_url": reverse(f"admin:{opts.app_label}_{opts.model_name}_change", args=[company.pk]),
            "lookup": lookup,
            "info": info,
            "state_label": registry.STATE_LABELS.get(info.state_code, info.state) if info else "",
            "rows": rows,
            "risks": risks,
            "statuses": {"found": registry.FOUND, "checked": registry.CHECKED,
                         "not_connected": registry.NOT_CONNECTED},
        }
        return TemplateResponse(request, "admin/companies/company/registry_check.html", context)
