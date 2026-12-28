"""API для кабінетів. Кожен список і кожна картка беруть дані лише через `access`."""

from django.utils.dateparse import parse_date
from rest_framework import viewsets
from rest_framework.decorators import api_view
from rest_framework.response import Response

from companies.models import Membership

from . import access, serializers as s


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
    scope = access.points
    serializer_class = s.PointSerializer


class OrderViewSet(ScopedViewSet):
    scope = access.orders
    serializer_class = s.OrderListSerializer
    detail_serializer_class = s.OrderDetailSerializer

    def get_queryset(self):
        return super().get_queryset().select_related(
            "customer", "shipper", "consignee", "loading_point", "unloading_point", "cargo_type"
        ).order_by("-number")


class TripViewSet(ScopedViewSet):
    scope = access.trips
    serializer_class = s.TripListSerializer
    detail_serializer_class = s.TripDetailSerializer

    def get_queryset(self):
        qs = super().get_queryset().select_related(
            "allocation__carrier", "allocation__order__loading_point",
            "allocation__order__unloading_point", "tractor", "trailer", "driver",
        ).order_by("-date", "-seq")
        params = self.request.query_params
        if params.get("status"):
            qs = qs.filter(status__in=params["status"].split(","))
        if params.get("order", "").isdigit():
            qs = qs.filter(allocation__order_id=int(params["order"]))
        return qs
