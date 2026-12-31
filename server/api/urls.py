from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import (
    actions, auth_views, company_views, dispute_views, driver_views, finance_views, insurance_views, invoice_views,
    media_views, registration_views, review_views,
    share_views,
    team_views, views, write_views,
)
from . import notification_views  # сповіщення (С-4) — окремим рядком, щоб не конфліктувати з іншими гілками
from . import counterparty_views  # контрагенти (С-5)
from . import driver_push_views  # push водію (рішення 29.12.2026)
from tracking import views as tracking_views  # П-6: дані публічної сторінки трекінгу
from . import registry_views  # автозаповнення з ЄДР (агент 6) — окремим рядком
from . import report_views  # звіти CSV (агент 1, хвиля В) — окремим рядком
from . import site_views  # склади: скарги, затримка, відмова, прогноз (агент 2, хвиля Д-1)
from . import change_views  # запити на зміну рейсу (агент 5, хвиля Д-1) — окремим рядком
from . import point_views  # спільний довідник точок і КАТОТТГ (агент 6, Д-1) — окремим рядком
from . import queue_views  # черга: електронна черга й слоти на точках (хвиля 2) — окремим рядком
from . import compensation_views  # компенсації недовозів і пошкоджень (задача 2.7) — окремим рядком
from . import own_fleet_views  # власний транспорт замовника (рішення 30.12.2026) — окремим рядком

app_name = "api"

router = DefaultRouter()
router.register("companies", views.CompanyViewSet, basename="company")
router.register("tractors", views.TractorViewSet, basename="tractor")
router.register("trailers", views.TrailerViewSet, basename="trailer")
router.register("drivers", views.DriverViewSet, basename="driver")
router.register("driver-assignments", views.DriverAssignmentViewSet, basename="driver-assignment")
router.register("trailer-couplings", views.TrailerCouplingViewSet, basename="trailer-coupling")
router.register("points", views.PointViewSet, basename="point")
router.register("orders", views.OrderViewSet, basename="order")
router.register("trips", views.TripViewSet, basename="trip")

urlpatterns = [
    path("auth/csrf/", auth_views.csrf, name="csrf"),
    path("auth/login/", auth_views.login_view, name="login"),
    path("auth/logout/", auth_views.logout_view, name="logout"),
    path("auth/demo-users/", auth_views.demo_users, name="demo-users"),
    path("auth/demo-login/", auth_views.demo_login, name="demo-login"),
    path("auth/register/", registration_views.register, name="register"),
    path("auth/verify-email/", auth_views.verify_email, name="verify-email"),
    path("auth/verify-email/resend/", auth_views.resend_verification, name="verify-email-resend"),
    path("auth/password-reset/", auth_views.password_reset_request, name="password-reset"),
    path("auth/password-reset/check/", auth_views.password_reset_check, name="password-reset-check"),
    path("auth/password-reset/confirm/", auth_views.password_reset_confirm, name="password-reset-confirm"),
    path("me/", views.me, name="me"),
    # Автозаповнення реквізитів з ЄДР (П-4, С-1)
    path("registry/lookup/", registry_views.lookup, name="registry-lookup"),
    # Сповіщення (С-4)
    path("notifications/", notification_views.notifications, name="notifications"),
    path("notifications/unread/", notification_views.unread_count, name="notifications-unread"),
    path("notifications/read-all/", notification_views.mark_all_read, name="notifications-read-all"),
    path("notifications/settings/", notification_views.notification_settings, name="notifications-settings"),
    path("notifications/<int:pk>/read/", notification_views.mark_read, name="notification-read"),
    # Контрагенти (С-5)
    path("counterparties/", counterparty_views.counterparties, name="counterparties"),
    path("counterparties/<int:pk>/", counterparty_views.counterparty, name="counterparty"),
    # П-6: трекінг за посиланням — без входу, лише за кодом посилання
    path("tracking/<str:token>/", tracking_views.public_data, name="tracking-public"),
    # Дії угоди (до роутера, щоб не перекривались адресами переглядів)
    path("catalog/", actions.catalog, name="catalog"),
    path("catalog/parties/", actions.catalog_parties, name="catalog-parties"),
    path("companies/<int:pk>/documents/", company_views.documents, name="company-documents"),
    path("company-documents/<int:pk>/file/", company_views.document_file, name="company-document-file"),
    path("finance/", finance_views.finance, name="finance"),
    path("trips/<int:pk>/reserve/", finance_views.reserve, name="trip-reserve"),
    # переадресація: доплата — додатковий резерв доплати за зміну маршруту
    path("trips/<int:pk>/reserve-redirect/", finance_views.reserve_redirect, name="trip-reserve-redirect"),
    # Рахунки, відгуки, страхування (агент 1, хвиля Б)
    path("trips/<int:pk>/invoices/", invoice_views.trip_invoices, name="trip-invoices"),
    path("trips/<int:pk>/invoices/<slug:kind>/", invoice_views.trip_invoice, name="trip-invoice"),
    path("trips/<int:pk>/review/", review_views.trip_review, name="trip-review"),
    path("companies/<int:pk>/reviews/", review_views.carrier_reviews, name="carrier-reviews"),
    path("reviews/<int:pk>/reply/", review_views.review_reply, name="review-reply"),
    path("orders/<int:pk>/insurance/", insurance_views.order_insurance, name="order-insurance"),
    path("orders/new/", actions.create_order, name="order-create"),
    path("orders/<int:pk>/publish/", actions.publish_order, name="order-publish"),
    # Завершення й скасування замовлення, звіти CSV (агент 1, хвиля В)
    path("orders/<int:pk>/complete/", actions.complete_order, name="order-complete"),
    path("orders/<int:pk>/cancel/", actions.cancel_order, name="order-cancel"),
    # Хвиля 4 (погоджене): зміна вікна завантаження замовником
    path("orders/<int:pk>/window/", actions.change_order_window, name="order-window"),
    path("reports/<slug:kind>/", report_views.report, name="report"),
    path("offers/<int:pk>/accept/", actions.accept_offer, name="offer-accept"),
    path("offers/<int:pk>/withdraw/", actions.withdraw_offer, name="offer-withdraw"),
    path("allocations/<int:pk>/sign/", actions.sign_contract, name="allocation-sign"),
    path("allocations/<int:pk>/contract/", actions.contract, name="allocation-contract"),
    # власний транспорт замовника (рішення 30.12.2026)
    path("orders/<int:pk>/own-trips/", own_fleet_views.take_own_trips, name="order-own-trips"),
    path("allocations/<int:pk>/release/", own_fleet_views.release_own_trips, name="allocation-release"),
    path("market/", actions.market, name="market"),
    path("market/<int:pk>/offer/", actions.make_offer, name="market-offer"),
    path("trips/new/", actions.create_trip, name="trip-create"),
    path("trips/forecast/", site_views.trips_forecast, name="trip-forecast"),
    path("trips/<int:pk>/site-report/", site_views.site_report, name="trip-site-report"),
    path("site-reports/<int:pk>/photo/", site_views.site_report_photo, name="site-report-photo"),
    path("trips/<int:pk>/cancel/", actions.cancel_trip, name="trip-cancel"),
    path("trips/<int:pk>/step/<slug:step>/", actions.trip_step, name="trip-step"),
    path("trips/<int:pk>/dispute/", dispute_views.open_dispute, name="trip-dispute"),
    path("trips/<int:pk>/incident/clear/", dispute_views.clear_incident, name="trip-incident-clear"),
    path("disputes/<int:pk>/respond/", dispute_views.respond_dispute, name="dispute-respond"),
    path("disputes/<int:pk>/escalate/", dispute_views.escalate_dispute, name="dispute-escalate"),
    path("disputes/<int:pk>/accept/", dispute_views.accept_dispute_decision, name="dispute-accept"),
    path("disputes/<int:pk>/object/", dispute_views.object_dispute_decision, name="dispute-object"),
    path("dispute-files/<int:pk>/", dispute_views.dispute_file, name="dispute-file"),
    # Запити на зміну рейсу: заміна машини чи водія, скасування замовником (агент 5, хвиля Д-1)
    path("trips/<int:pk>/changes/", change_views.trip_changes, name="trip-changes"),
    # переадресація: додаткова угода до договору-заявки (до загального шляху дій — щоб не перехопив slug)
    path("trip-changes/<int:pk>/addendum/", change_views.addendum, name="trip-change-addendum"),
    # переадресація: доплата — пропозиція складу змінити маршрут і рішення замовника щодо неї
    path("trips/<int:pk>/route-proposals/", change_views.propose_route, name="trip-route-propose"),
    path("route-proposals/<int:pk>/dismiss/", change_views.dismiss_proposal, name="route-proposal-dismiss"),
    path("trip-changes/<int:pk>/<slug:action>/", change_views.change_action, name="trip-change-action"),
    path("trips/<int:pk>/share/", share_views.trip_share, name="trip-share"),
    path("trip-events/<int:pk>/photo/", media_views.trip_event_photo, name="trip-event-photo"),
    # Водій: запрошення з кабінету перевізника і мобільна сторінка за посиланням
    path("drivers/<int:pk>/invite/", driver_views.invite_driver, name="driver-invite"),
    path("drivers/<int:pk>/revoke/", driver_views.revoke_driver, name="driver-revoke"),
    path("driver-login/", driver_views.driver_login_status, name="driver-login-status"),
    path("driver-login/request/", driver_views.driver_login_request, name="driver-login-request"),
    path("driver-login/verify/", driver_views.driver_login_verify, name="driver-login-verify"),
    path("driver/<str:token>/", driver_views.driver_home, name="driver-home"),
    path("driver/<str:token>/logout/", driver_views.driver_logout, name="driver-logout"),
    # push водію: сповіщення на сторінці водія й підписка на push (рішення 29.12.2026)
    path("driver/<str:token>/notices/", driver_push_views.driver_notices, name="driver-notices"),
    path("driver/<str:token>/notices/read/", driver_push_views.driver_notices_read, name="driver-notices-read"),
    path("driver/<str:token>/push/subscribe/", driver_push_views.driver_push_subscribe, name="driver-push-subscribe"),
    path("driver/<str:token>/push/unsubscribe/", driver_push_views.driver_push_unsubscribe,
         name="driver-push-unsubscribe"),
    path("driver/<str:token>/trips/<int:pk>/<slug:step>/", driver_views.driver_step, name="driver-step"),
    # Колеги компанії (С-2) і прийняття запрошення за посиланням
    path("team/", team_views.team, name="team"),
    path("team/invite/", team_views.invite, name="team-invite"),
    path("team/invitations/<int:pk>/revoke/", team_views.revoke_invitation, name="team-invitation-revoke"),
    path("team/members/<int:pk>/update/", team_views.update_member, name="team-member-update"),
    path("team/members/<int:pk>/dismiss/", team_views.dismiss_member, name="team-member-dismiss"),
    path("team/members/<int:pk>/<slug:action>/", team_views.set_member_access, name="team-member-access"),
    path("invite/<str:token>/", team_views.invitation_view, name="invitation"),
    path("invite/<str:token>/accept/", team_views.accept_invitation, name="invitation-accept"),
    # Свої дані з кабінету: автопарк, прив'язки, точки, реквізити (write_views.py)
    *[
        p
        for kind in write_views.FLEET
        for p in (
            path(f"{kind}/new/", write_views.fleet_create, {"kind": kind}, name=f"{kind}-create"),
            path(f"{kind}/<int:pk>/edit/", write_views.fleet_update, {"kind": kind}, name=f"{kind}-update"),
            path(f"{kind}/<int:pk>/scan/<slug:field>/", write_views.fleet_scan, {"kind": kind},
                 name=f"{kind}-scan"),
        )
    ],
    *[
        p
        for kind in write_views.LINKS
        for p in (
            path(f"{kind}/new/", write_views.link_create, {"kind": kind}, name=f"{kind}-create"),
            path(f"{kind}/<int:pk>/edit/", write_views.link_update, {"kind": kind}, name=f"{kind}-update"),
        )
    ],
    # Спільний довідник точок і КАТОТТГ (point_views.py, Д-1)
    path("points/new/", point_views.point_create, name="point-create"),
    path("points/catalog/", point_views.catalog, name="point-catalog"),
    path("points/duplicates/", point_views.duplicates, name="point-duplicates"),
    path("points/<int:pk>/edit/", point_views.point_update, name="point-update"),
    path("points/<int:pk>/title-doc/", point_views.point_title_doc, name="point-title-doc"),
    path("points/<int:pk>/link/", point_views.point_link, name="point-link"),
    path("points/<int:pk>/unlink/", point_views.point_unlink, name="point-unlink"),
    path("points/<int:pk>/claim/", point_views.point_claim, name="point-claim"),
    path("points/<int:pk>/suggest/", point_views.point_suggest, name="point-suggest"),
    path("points/<int:pk>/corrections/", point_views.point_corrections, name="point-corrections"),
    path("points/corrections/<int:pk>/resolve/", point_views.correction_resolve, name="point-correction-resolve"),
    path("territories/", point_views.territories, name="territories"),
    path("companies/<int:pk>/edit/", write_views.company_update, name="company-update"),
    # черга: електронна черга й слоти на точках (хвиля 2, queue_views.py)
    path("queue/points/", queue_views.queue_points, name="queue-points"),
    path("queue/points/<int:pk>/", queue_views.queue_point, name="queue-point"),
    path("queue/points/<int:pk>/slots/", queue_views.point_slots, name="queue-point-slots"),
    path("queue/points/<int:pk>/<slug:action>/", queue_views.queue_point_action, name="queue-point-action"),
    path("queue/visits/<int:pk>/<slug:action>/", queue_views.visit_action, name="queue-visit-action"),
    path("trips/<int:pk>/queue/", queue_views.trip_queue, name="trip-queue"),
    path("trips/<int:pk>/queue/book/", queue_views.trip_queue_book, name="trip-queue-book"),
    # Компенсації: претензія, акт врегулювання, коригування простою (задача 2.7)
    path("trips/<int:pk>/compensations/", compensation_views.trip_compensations, name="trip-compensations"),
    path("disputes/<int:pk>/claim/", compensation_views.form_claim, name="dispute-claim"),
    path("compensations/<int:pk>/", compensation_views.compensation_document, name="compensation"),
    path("compensations/<int:pk>/sign/", compensation_views.sign_settlement, name="compensation-sign"),
    path("compensations/<int:pk>/method/", compensation_views.set_method, name="compensation-method"),
    path("", include(router.urls)),
]

# Документи ТЗ: результат перевірки, скарги «Повідомити про невідповідність», відповідь перевізника
from . import fleet_doc_views  # noqa: E402

urlpatterns += [
    path("trips/<int:pk>/fleet-docs/", fleet_doc_views.trip_fleet_docs, name="trip-fleet-docs"),
    path("trips/<int:pk>/fleet-complaint/", fleet_doc_views.trip_fleet_complaint, name="trip-fleet-complaint"),
    path("fleet-docs/", fleet_doc_views.carrier_fleet_docs, name="fleet-docs"),
    path("fleet-complaints/<int:pk>/reply/", fleet_doc_views.reply_fleet_complaint, name="fleet-complaint-reply"),
    path("fleet-complaints/<int:pk>/photo/", fleet_doc_views.fleet_complaint_photo, name="fleet-complaint-photo"),
]

# --- Карта замовлень (як на DimRia): мітки, деталі угоди, збережені пошуки перевізника ---------
from . import market_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns = [
    path("market/map/", market_views.market_map, name="market-map"),
    path("market/searches/", market_views.market_searches, name="market-searches"),
    path("market/searches/<int:pk>/", market_views.market_search, name="market-search"),
    path("market/<int:pk>/", market_views.market_detail, name="market-detail"),
] + urlpatterns

# --- карта: координати й відгуки — відгуки перевізників про замовників (хвиля 2) ----------------
from . import customer_review_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns += [
    path("trips/<int:pk>/customer-review/", customer_review_views.trip_customer_review, name="trip-customer-review"),
    path("companies/<int:pk>/customer-reviews/", customer_review_views.customer_reviews, name="customer-reviews"),
    path("customer-reviews/<int:pk>/reply/", customer_review_views.customer_review_reply,
         name="customer-review-reply"),
]

# --- посилання на замовлення для знайомих перевізників (рішення 30.12.2026) ----------------------
from . import order_share_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns = [
    path("orders/<int:pk>/share-links/", order_share_views.order_share_links, name="order-share-links"),
    path("order-share-links/<int:pk>/revoke/", order_share_views.revoke_share_link, name="order-share-link-revoke"),
    path("share/<str:token>/", order_share_views.share_page, name="order-share-page"),
    path("share/<str:token>/accept/", order_share_views.share_accept, name="order-share-accept"),
] + urlpatterns

# --- узгодження договору-заявки до підпису (хвиля 5) ------------------------------------------------
from . import contract_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns += [
    path("allocations/<int:pk>/negotiation/", contract_views.negotiation, name="allocation-negotiation"),
    path("allocations/<int:pk>/revisions/", contract_views.propose, name="allocation-revision-propose"),
    path("contract-revisions/<int:pk>/accept/", contract_views.accept_revision, name="contract-revision-accept"),
    path("contract-revisions/<int:pk>/reject/", contract_views.reject_revision, name="contract-revision-reject"),
    path("contract-revisions/<int:pk>/withdraw/", contract_views.withdraw_revision, name="contract-revision-withdraw"),
]

# --- дашборди за період (хвиля 5): замовник, перевізник, склад — api/analytics.py -----------------
from . import analytics  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns = [
    path("analytics/<slug:role>/", analytics.analytics, name="analytics"),
] + urlpatterns

# --- ТТН: серія номерів відправника й реєстр ТТН (хвиля 5) ---------------------------------------
from . import ttn_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns = [
    path("companies/<int:pk>/ttn-series/", ttn_views.ttn_series, name="company-ttn-series"),
    path("ttn/", ttn_views.ttn_registry, name="ttn-registry"),
] + urlpatterns

# --- коригування рахунків (хвиля 6): коригування до рахунку — api/correction_views.py --------------
from . import correction_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns = [
    path("trips/<int:pk>/corrections/", correction_views.trip_corrections, name="trip-corrections"),
    path("trips/<int:pk>/corrections/<int:cid>/", correction_views.correction_document, name="trip-correction"),
] + urlpatterns

# --- місячний акт платформи й акт звірки (billing/statements.py, billing/reconciliation.py) -------
from . import statement_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns = [
    path("platform-acts/", statement_views.platform_acts, name="platform-acts"),
    path("platform-acts/<int:pk>/", statement_views.platform_act, name="platform-act"),
    path("platform-acts/<int:pk>/sign/", statement_views.platform_act_sign, name="platform-act-sign"),
    path("platform-acts/<int:pk>/object/", statement_views.platform_act_object, name="platform-act-object"),
    path("reconciliation/", statement_views.reconciliation_view, name="reconciliation"),
] + urlpatterns

# --- рахунок і акт на фрахт з вибраних ТТН (billing/freight_bills.py) --------------------------------
from . import freight_bill_views  # noqa: E402 — окремим блоком, щоб не конфліктувати з іншими гілками

urlpatterns = [
    path("freight-bills/", freight_bill_views.freight_bills, name="freight-bills"),
    path("freight-bills/new/", freight_bill_views.freight_bill_create, name="freight-bill-create"),
    path("freight-bills/<int:pk>/", freight_bill_views.freight_bill, name="freight-bill"),
    path("freight-bills/<int:pk>/sign/", freight_bill_views.freight_bill_sign, name="freight-bill-sign"),
    path("freight-bills/<int:pk>/object/", freight_bill_views.freight_bill_object, name="freight-bill-object"),
    path("freight-bills/<int:pk>/cancel/", freight_bill_views.freight_bill_cancel, name="freight-bill-cancel"),
] + urlpatterns
