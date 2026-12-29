"""API для кабінетів. Кожен список і кожна картка беруть дані лише через `access`."""

from django.db.models import prefetch_related_objects
from django.utils.dateparse import parse_date
from rest_framework import viewsets
from rest_framework.decorators import api_view
from rest_framework.response import Response

from companies.models import Membership
from orders.models import Order
from trips.models import Trip

from . import access, bulk, filters, serializers as s
from .pagination import paginated


@api_view(["GET"])
def me(request):
    """Хто увійшов і в яких компаніях працює."""
    user = request.user
    memberships = (
        Membership.objects.filter(user=user, is_active=True).select_related("company")
        .order_by("company__name")
    )
    notice = ""
    if not memberships:
        # Людина без доступу до кабінету: пояснюємо чому, замість помилки.
        disabled = Membership.objects.filter(user=user, is_active=False).select_related("company").first()
        notice = (
            f"Ваш доступ до кабінету компанії {disabled.company} вимкнено. Зверніться до адміністратора своєї компанії."
            if disabled else
            "Ви не працюєте в жодній компанії на платформі. Щоб працювати в кабінеті, попросіть адміністратора "
            "компанії надіслати вам запрошення на цю пошту."
        )
    blocked = None
    if memberships:
        company = memberships[0].company
        if company.blocked_at is not None:
            # Працівники заблокованої компанії бачать кабінет лише для перегляду (ОП-2).
            notice = access.blocked_text(company)
            blocked = {"at": company.blocked_at, "reason": company.block_reason}
    return Response({
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email_verified": user.email_verified,
        "memberships": s.MyMembershipSerializer(memberships, many=True).data,
        "notice": notice,
        "company_blocked": blocked,
    })


class ScopedViewSet(viewsets.ReadOnlyModelViewSet):
    """Перегляд списку й картки; набір записів задає функція правила доступу."""

    scope = None  # функція з access, напр. access.tractors
    detail_serializer_class = None

    def get_queryset(self):
        return type(self).scope(self.request.user)

    def get_serializer_class(self):
        if self.action == "retrieve" and self.detail_serializer_class:
            return self.detail_serializer_class
        return self.serializer_class


class CompanyViewSet(ScopedViewSet):
    scope = access.companies
    serializer_class = s.CompanySerializer


class TractorViewSet(ScopedViewSet):
    scope = access.tractors
    serializer_class = s.TractorSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        try:
            on = parse_date(self.request.query_params.get("on") or "")
        except ValueError:  # дата правильної форми, але неіснуюча, напр. 2026-13-01
            on = None
        if on:
            ctx["on"] = on
        return ctx


class TrailerViewSet(ScopedViewSet):
    scope = access.trailers
    serializer_class = s.TrailerSerializer


class DriverViewSet(ScopedViewSet):
    scope = access.drivers
    serializer_class = s.DriverSerializer

    def get_queryset(self):
        return super().get_queryset().select_related("app_access")


class DriverAssignmentViewSet(ScopedViewSet):
    scope = access.driver_assignments
    serializer_class = s.DriverAssignmentSerializer

    def get_queryset(self):
        return super().get_queryset().select_related("tractor", "driver")


class TrailerCouplingViewSet(ScopedViewSet):
    scope = access.trailer_couplings
    serializer_class = s.TrailerCouplingSerializer

    def get_queryset(self):
        return super().get_queryset().select_related("tractor", "trailer")


class PointViewSet(ScopedViewSet):
    """«Мої точки» (Д-1): власник або пов'язана компанія. Пошук у спільному довіднику — point_views.catalog."""

    scope = access.points
    serializer_class = s.PointSerializer

    def get_queryset(self):
        from .point_views import _with_relations
        return _with_relations(super().get_queryset()).order_by("name", "id")

    def get_serializer_context(self):
        from .point_views import _context
        return {**super().get_serializer_context(), **_context(self.request)}


class OrderViewSet(ScopedViewSet):
    """Список: фільтри й пошук — `filters.filter_orders`; сторінки — з ?limit= (див. pagination.py)."""

    scope = access.orders
    serializer_class = s.OrderListSerializer
    detail_serializer_class = s.OrderDetailSerializer

    def get_queryset(self):
        # Набір з access — підзапитом: DISTINCT по всіх колонках широкого запиту на тисячах рядків повільний.
        return Order.objects.filter(pk__in=access.orders(self.request.user).values("pk")).select_related(
            "customer", "shipper", "consignee", "loading_point", "unloading_point", "cargo_type"
        ).order_by("-number")

    def list(self, request, *args, **kwargs):
        base = filters.filter_orders(self.get_queryset(), request.query_params, request.user, with_status=False)
        qs = filters.filter_orders(base, request.query_params).order_by("-number", "-id")

        def serialize(rows):
            prefetch_related_objects(rows, bulk.ALLOCATIONS)
            ctx = {**self.get_serializer_context(), "bulk": bulk.orders_context(request.user, rows)}
            return s.OrderListSerializer(rows, many=True, context=ctx).data

        return paginated(request, qs, serialize, status_counts=lambda: filters.status_counts(base))


class TripViewSet(ScopedViewSet):
    """Список: фільтри, пошук і порядок — `filters.filter_trips`/`sort_trips`; сторінки — з ?limit=."""

    scope = access.trips
    serializer_class = s.TripListSerializer
    detail_serializer_class = s.TripDetailSerializer

    # Який набір показує список: «Рейси» й карта — робочі рейси; ?scope=shipped — історія відправника
    # «Відвантажено» (машини вже виїхали з його точок). Картка рейсу (detail) — усе, що можна відкрити.
    LIST_SCOPES = {"shipped": access.shipped_trips}

    def _scoped(self, scope):
        # Набір з access — підзапитом (див. OrderViewSet): так у 5 разів швидше на 3000 рейсів.
        return Trip.objects.filter(pk__in=scope(self.request.user).values("pk")).select_related(
            "allocation__carrier", "allocation__order__customer", "allocation__order__loading_point",
            "allocation__order__unloading_point", "tractor", "trailer", "driver",
        ).order_by("-date", "-seq")

    def get_queryset(self):
        return self._scoped(access.trips)

    def list(self, request, *args, **kwargs):
        params = request.query_params
        scope = self.LIST_SCOPES.get(params.get("scope"), access.working_trips)
        base = filters.filter_trips(self._scoped(scope).defer("ttn_data"), params, request.user, with_status=False)
        qs = filters.sort_trips(filters.filter_trips(base, params), params)

        def serialize(rows):
            ctx = {**self.get_serializer_context(), "bulk": bulk.trips_context(rows)}
            return s.TripListSerializer(rows, many=True, context=ctx).data

        # Лічильники вкладок — по рейсах без фільтра статусу й позначок (вкладки їх і задають)
        plain = {k: v for k, v in params.items() if k not in ("dispute", "incident")}
        base = filters.filter_trips(self.get_queryset().defer("ttn_data"), plain, request.user, with_status=False)
        return paginated(request, qs, serialize, status_counts=lambda: filters.status_counts(base),
                         flag_counts=lambda: filters.flag_counts(base))
