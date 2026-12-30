"""Адреси інтеграцій: кабінет (/api/integrations/…) і дані для облікових систем (/api/v1/…)."""

from django.urls import path

from . import api_v1, cabinet

cabinet_urls = ([
    path("", cabinet.overview, name="overview"),
    path("keys/", cabinet.create_key, name="key-create"),
    path("keys/<int:pk>/revoke/", cabinet.revoke_key, name="key-revoke"),
    path("webhooks/", cabinet.create_webhook, name="webhook-create"),
    path("webhooks/<int:pk>/", cabinet.webhook, name="webhook"),
    path("webhooks/<int:pk>/secret/", cabinet.webhook_secret, name="webhook-secret"),
    path("external-refs/", cabinet.external_refs, name="external-refs"),
    path("external-refs/<int:pk>/", cabinet.external_ref, name="external-ref"),
], "integrations")

v1_urls = ([
    path("", api_v1.index, name="index"),
    path("orders/", api_v1.orders, name="orders"),
    path("trips/", api_v1.trips, name="trips"),
    path("invoices/", api_v1.invoices, name="invoices"),
    path("acts/", api_v1.acts, name="acts"),
    path("counterparties/", api_v1.counterparties, name="counterparties"),
    path("external-refs/", api_v1.external_refs, name="external-refs"),
], "v1")
