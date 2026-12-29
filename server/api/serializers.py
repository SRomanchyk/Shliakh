"""Які поля бачить кожен учасник. Приховування цін і персональних даних — тут,
за правилами з `access.py`."""

from django.utils import timezone
from rest_framework import serializers

from companies import roles as perm
from companies.models import Company, Membership
from fleet.models import Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling
from orders.models import Allocation, Offer, Order
from points.models import Point, PointCorrection, Territory
from tracking.services import VISIBLE, estimate_eta, last_position, remaining_km
from trips.models import Dispute, Trip, TripEvent, carrier_rating, order_progress
from trips.services import completion_state, idle_time

from . import access
from .bulk import order_progress_from


def _user(ctx):
    return ctx["request"].user


def _bulk(ctx, key):
    """Дані, підготовлені списком пачкою (api/bulk.py); None — рахувати для одного запису."""
    return (ctx.get("bulk") or {}).get(key)


# --- Компанії ------------------------------------------------------------------------------

class CompanyBriefSerializer(serializers.ModelSerializer):
    title = serializers.CharField(source="__str__")

    class Meta:
        model = Company
        fields = ["id", "title", "code"]


class CompanySerializer(serializers.ModelSerializer):
    title = serializers.CharField(source="__str__")
    roles = serializers.ListField(read_only=True)
    accreditation_display = serializers.CharField(source="get_accreditation_display")

    class Meta:
        model = Company
        fields = [
            "id", "title", "legal_form", "name", "code", "is_vat_payer", "vat_number",
            "legal_address", "phone", "email", "iban", "bank_name",
            "is_customer", "is_carrier", "is_shipper", "is_consignee", "roles",
            "accreditation", "accreditation_display",
        ]


class MyMembershipSerializer(serializers.ModelSerializer):
    company = CompanySerializer()
    position_display = serializers.CharField(source="get_position_display")
    solo = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    def get_solo(self, obj) -> bool:
        """Компанія з однієї працюючої людини: їй можна все, незалежно від посади."""
        return perm.is_solo(obj)

    def get_permissions(self, obj) -> dict:
        """Права за посадою (companies/roles.py) — кабінет ховає кнопки, сервер однаково перевіряє."""
        return perm.permissions(obj)

    class Meta:
        model = Membership
        fields = ["company", "position", "position_display", "is_admin", "can_sign", "solo", "permissions"]


# --- Автопарк ------------------------------------------------------------------------------

class VehicleFields(serializers.ModelSerializer):
    ownership_display = serializers.CharField(source="get_ownership_display")
    has_reg_cert_scan = serializers.SerializerMethodField()
    has_ownership_scan = serializers.SerializerMethodField()

    # Скани не віддаємо посиланням: файли поки не захищені перевіркою прав.
    def get_has_reg_cert_scan(self, obj):
        return bool(obj.reg_cert_scan)

    def get_has_ownership_scan(self, obj):
        return bool(obj.ownership_scan)

    common = [
        "id", "carrier", "make_model", "plate", "year", "reg_cert_number", "has_reg_cert_scan",
        "ownership", "ownership_display", "ownership_doc", "ownership_valid_to", "has_ownership_scan",
        "is_active",
    ]


class TractorSerializer(VehicleFields):
    driver_today = serializers.SerializerMethodField()
    trailer_today = serializers.SerializerMethodField()

    def _day(self):
        # ?on=РРРР-ММ-ДД — на яку дату показати водія й причіп (для призначення рейсу)
        return self.context.get("on") or timezone.localdate()

    def get_driver_today(self, obj):
        d = obj.driver_on(self._day())
        return {"id": d.id, "name": d.full_name} if d else None

    def get_trailer_today(self, obj):
        t = obj.trailer_on(self._day())
        return {"id": t.id, "plate": t.plate, "body": t.get_body_display(), "body_code": t.body,
                "capacity_t": t.capacity_t} if t else None

    class Meta:
        model = Tractor
        fields = VehicleFields.common + ["vin", "driver_today", "trailer_today"]


class TrailerSerializer(VehicleFields):
    kind_display = serializers.CharField(source="get_kind_display")
    body_display = serializers.CharField(source="get_body_display")

    class Meta:
        model = Trailer
        fields = VehicleFields.common + [
            "kind", "kind_display", "body", "body_display", "capacity_t", "volume_m3", "vin",
        ]


class DriverSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    categories = serializers.ListField(read_only=True)
    has_license_scan = serializers.SerializerMethodField()
    app_access = serializers.SerializerMethodField()

    def get_has_license_scan(self, obj):
        return bool(obj.license_scan)

    def get_app_access(self, obj):
        acc = getattr(obj, "app_access", None)
        if acc is None:
            return None
        return {"active": acc.is_active, "created_at": acc.created_at, "last_seen_at": acc.last_seen_at}

    class Meta:
        model = Driver
        fields = [
            "id", "carrier", "last_name", "first_name", "middle_name", "full_name", "phone",
            "license_number", "license_categories", "categories", "license_valid_to",
            "has_license_scan", "medical_valid_to", "is_active", "app_access",
        ]


class DriverAssignmentSerializer(serializers.ModelSerializer):
    tractor_plate = serializers.CharField(source="tractor.plate")
    driver_name = serializers.CharField(source="driver.full_name")

    class Meta:
        model = DriverAssignment
        fields = ["id", "tractor", "tractor_plate", "driver", "driver_name", "date_from", "date_to", "note"]


class TrailerCouplingSerializer(serializers.ModelSerializer):
    tractor_plate = serializers.CharField(source="tractor.plate")
    trailer_plate = serializers.CharField(source="trailer.plate")

    class Meta:
        model = TrailerCoupling
        fields = ["id", "tractor", "tractor_plate", "trailer", "trailer_plate", "date_from", "date_to", "note"]


# --- Точки ---------------------------------------------------------------------------------

class PointBriefSerializer(serializers.ModelSerializer):
    verified = serializers.BooleanField(source="is_verified", read_only=True)

    class Meta:
        model = Point
        fields = ["id", "name", "address", "lat", "lng", "hours", "verified"]


class TerritorySerializer(serializers.ModelSerializer):
    label = serializers.CharField(read_only=True)
    full_label = serializers.CharField(read_only=True)

    class Meta:
        model = Territory
        fields = ["id", "code", "name", "category", "level", "label", "full_label", "is_demo"]


class PointSerializer(serializers.ModelSerializer):
    """Точка спільного довідника. Контекст: company_ids — компанії користувача (що можна змінювати),
    contacts — чи показувати контакт (лише акредитованим; свої точки — завжди)."""

    kind_display = serializers.CharField(source="get_kind_display")
    use_display = serializers.CharField(source="get_use_display")
    queue_mode_display = serializers.CharField(source="get_queue_mode_display", read_only=True)
    verification_display = serializers.CharField(source="get_verification_display", read_only=True)
    verified = serializers.BooleanField(source="is_verified", read_only=True)
    settlement_label = serializers.SerializerMethodField()
    oblast = serializers.SerializerMethodField()
    owner_name = serializers.SerializerMethodField()
    maps_url = serializers.CharField(source="google_maps_url", read_only=True)
    has_title_doc_scan = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()
    is_mine = serializers.SerializerMethodField()
    my_link = serializers.SerializerMethodField()
    my_claim = serializers.SerializerMethodField()
    open_corrections = serializers.SerializerMethodField()

    def _ids(self):
        ids = self.context.get("company_ids")
        if ids is None:
            ids = self.context["company_ids"] = access.company_ids(_user(self.context))
        return ids

    def get_settlement_label(self, obj):
        return obj.settlement.full_label if obj.settlement_id else ""

    def get_oblast(self, obj):
        o = obj.settlement.oblast if obj.settlement_id else None
        return {"id": o.id, "label": o.label} if o else None

    def get_owner_name(self, obj):
        return str(obj.company) if obj.company_id else ""

    def get_has_title_doc_scan(self, obj):
        return bool(obj.title_doc_scan) if self.get_is_owner(obj) else None

    def get_can_edit(self, obj):
        return obj.can_edit(self._ids())

    def get_is_owner(self, obj):
        return obj.company_id in self._ids()

    def _links(self, obj):
        return [link for link in obj.links.all() if link.company_id in self._ids()]

    def get_is_mine(self, obj):
        return self.get_is_owner(obj) or bool(self._links(obj))

    def get_my_link(self, obj):
        links = self._links(obj)
        return links[0].source if links else None

    def get_my_claim(self, obj):
        claims = [c for c in obj.claims.all() if c.company_id in self._ids()]
        claims.sort(key=lambda c: c.created_at, reverse=True)
        return {"status": claims[0].status, "status_display": claims[0].get_status_display(),
                "decision_note": claims[0].decision_note} if claims else None

    def get_open_corrections(self, obj):
        if not self.get_is_owner(obj) and not obj.can_edit(self._ids()):
            return None
        return sum(1 for c in obj.corrections.all() if c.status == "open")

    def to_representation(self, obj):
        data = super().to_representation(obj)
        if not self.context.get("contacts", True) and not data["is_mine"]:
            data["contact_name"] = data["contact_phone"] = ""
        return data

    class Meta:
        model = Point
        fields = [
            "id", "company", "owner_name", "added_by", "name", "kind", "kind_display", "use", "use_display",
            "settlement", "settlement_label", "oblast", "street", "building", "address",
            "lat", "lng", "maps_url", "entrance_note", "hours", "schedule", "throughput_per_hour",
            "queue_mode", "queue_mode_display", "ramps", "has_scales", "scales_max_t",
            "contact_name", "contact_phone", "queue_required", "is_active",
            "verification", "verification_display", "verified", "verified_at", "title_doc_kind",
            "has_title_doc_scan", "can_edit", "is_owner", "is_mine", "my_link", "my_claim", "open_corrections",
        ]


class PointCorrectionSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    company_name = serializers.SerializerMethodField()

    def get_company_name(self, obj):
        # Власник бачить, хто пропонує (щоб уточнити); для скарг на ТЗ правило інше — там автор прихований
        return str(obj.company) if obj.company_id else ""

    class Meta:
        model = PointCorrection
        fields = ["id", "point", "company_name", "text", "status", "status_display", "reply", "created_at",
                  "resolved_at"]


# --- Замовлення ----------------------------------------------------------------------------

class OfferSerializer(serializers.ModelSerializer):
    carrier = CompanyBriefSerializer()
    status_display = serializers.CharField(source="get_status_display")
    carrier_rating = serializers.SerializerMethodField()

    def get_carrier_rating(self, obj):
        bulk = _bulk(self.context, "ratings")
        if bulk is not None and obj.carrier_id in bulk:
            return bulk[obj.carrier_id]
        return carrier_rating(obj.carrier_id)

    rate = serializers.SerializerMethodField()

    def get_rate(self, obj):
        """Ставку бачать посади, що бачать суми. Диспетчер перевізника бачить ставку своєї пропозиції,
        доки її не прийнято (сам її вводив); прийнята ставка — це вже фрахт за договором."""
        user = _user(self.context)
        if access.sees_money(user):
            return obj.rate
        own = obj.carrier_id in access.company_ids(user)
        return obj.rate if own and obj.status != Offer.Status.ACCEPTED else None

    class Meta:
        model = Offer
        fields = ["id", "carrier", "carrier_rating", "rate", "trips", "comment", "status", "status_display",
                  "created_at"]


class AllocationSerializer(serializers.ModelSerializer):
    carrier = CompanyBriefSerializer()
    contract_status_display = serializers.CharField(source="get_contract_status_display")
    volume_t = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    rate = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()
    carrier_rating = serializers.SerializerMethodField()

    def get_carrier_rating(self, obj):
        return carrier_rating(obj.carrier_id)

    def _price_ok(self, obj):
        return access.sees_freight_price(_user(self.context), obj.order, obj)

    def get_rate(self, obj):
        return obj.rate if self._price_ok(obj) else None

    def get_amount(self, obj):
        return obj.amount if self._price_ok(obj) else None

    class Meta:
        model = Allocation
        fields = [
            "id", "carrier", "carrier_rating", "trips", "volume_t", "rate", "amount",
            "contract_number", "contract_status", "contract_status_display", "signed_at",
        ]


class OrderListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display")
    customer = CompanyBriefSerializer()
    shipper = CompanyBriefSerializer()
    consignee = CompanyBriefSerializer()
    loading_point = PointBriefSerializer()
    unloading_point = PointBriefSerializer()
    cargo_type = serializers.CharField(source="cargo_type.name")
    body_display = serializers.CharField(source="get_body_display")
    rate_unit_display = serializers.CharField(source="get_rate_unit_display")
    planned_trips = serializers.IntegerField(read_only=True)
    allocated_trips = serializers.SerializerMethodField()
    progress = serializers.SerializerMethodField()
    my_roles = serializers.SerializerMethodField()
    budget_rate = serializers.SerializerMethodField()
    carriers = serializers.SerializerMethodField()
    loading_idle_rate = serializers.SerializerMethodField()
    unloading_idle_rate = serializers.SerializerMethodField()

    def _sees_idle_rate(self, obj) -> bool:
        # Ставки простою — умова угоди між замовником і перевізником; відправник і одержувач бачать
        # лише норми безкоштовного часу (loading_free_hours, unloading_free_hours). Посада без права
        # «суми» (диспетчер) ставок теж не бачить.
        user = _user(self.context)
        return bool(access.roles_in_order(user, obj) & {access.CUSTOMER, access.CARRIER}) and access.sees_money(user)

    def get_loading_idle_rate(self, obj):
        return obj.loading_idle_rate if self._sees_idle_rate(obj) else None

    def get_unloading_idle_rate(self, obj):
        return obj.unloading_idle_rate if self._sees_idle_rate(obj) else None

    def get_allocated_trips(self, obj) -> int:
        bulk = _bulk(self.context, "allocated")
        return bulk[obj.id] if bulk is not None and obj.id in bulk else obj.allocated_trips

    def get_carriers(self, obj):
        bulk = _bulk(self.context, "carriers")
        if bulk is not None and obj.id in bulk:
            return bulk[obj.id]
        return [str(a.carrier) for a in access.visible_allocations(_user(self.context), obj)]

    def get_progress(self, obj):
        bulk = _bulk(self.context, "progress")
        if bulk is not None:
            return order_progress_from(obj, bulk.get(obj.id))
        return order_progress(obj)

    def get_my_roles(self, obj):
        return sorted(access.roles_in_order(_user(self.context), obj))

    def get_budget_rate(self, obj):
        user = _user(self.context)
        return obj.budget_rate if access.CUSTOMER in access.roles_in_order(user, obj) and access.sees_money(user) \
            else None

    class Meta:
        model = Order
        fields = [
            "id", "number", "status", "status_display", "customer", "shipper", "consignee",
            "loading_point", "unloading_point", "cargo_type", "cargo_name", "cargo_price_per_t",
            "packaging", "accompanying_docs", "total_t", "trip_t", "body", "body_display",
            "temperature", "date_from", "date_to", "rate_unit", "rate_unit_display", "budget_rate",
            "distance_km", "planned_trips", "allocated_trips", "progress", "my_roles", "carriers",
            "insured", "insured_sum", "insurer", "policy_number",
            "loading_free_hours", "loading_idle_rate", "unloading_free_hours", "unloading_idle_rate",
            "loading_point_note", "unloading_point_note",
        ]


class OrderDetailSerializer(OrderListSerializer):
    allocations = serializers.SerializerMethodField()
    offers = serializers.SerializerMethodField()
    notes = serializers.SerializerMethodField()

    def get_allocations(self, obj):
        return AllocationSerializer(
            access.visible_allocations(_user(self.context), obj), many=True, context=self.context
        ).data

    def get_offers(self, obj):
        return OfferSerializer(access.visible_offers(_user(self.context), obj), many=True, context=self.context).data

    def get_notes(self, obj):
        return obj.notes if access.CUSTOMER in access.roles_in_order(_user(self.context), obj) else ""

    closing = serializers.SerializerMethodField()

    def get_closing(self, obj):
        """Закриття замовлення (агент 1, хвиля В): коли й чому закрито; замовнику — що можна зробити."""
        data = {"closed_at": obj.closed_at, "reason": obj.close_reason,
                "auto": obj.status == Order.Status.COMPLETED and obj.closed_at is not None and obj.closed_by_id is None}
        if access.CUSTOMER in access.roles_in_order(_user(self.context), obj):
            state = completion_state(obj)
            data |= {k: state[k] for k in ("can_complete", "can_cancel", "blockers", "tolerance_percent")}
            if not access.can(_user(self.context), perm.ORDERS):  # посада: керівник або логіст
                data["can_complete"] = data["can_cancel"] = False
        return data

    class Meta(OrderListSerializer.Meta):
        fields = OrderListSerializer.Meta.fields + ["allocations", "offers", "notes", "closing"]


# --- Рейси (ТТН) ---------------------------------------------------------------------------

class TripEventSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display")
    has_photo = serializers.SerializerMethodField()

    class Meta:
        model = TripEvent
        fields = ["id", "kind", "kind_display", "status", "at", "note", "delay_min", "has_photo"]

    def get_has_photo(self, obj) -> bool:
        # Сам файл віддає лише захищений маршрут api:trip-event-photo.
        return bool(obj.photo)


class DisputeSerializer(serializers.ModelSerializer):
    """Спір бачать усі учасники рейсу. Хто саме відкрив — лише компанія й роль;
    чернетку рішення оператора не показуємо, доки рішення не ухвалено."""

    reason_display = serializers.CharField(source="get_reason_display")
    state_display = serializers.CharField(source="get_state_display")
    opened_role_display = serializers.CharField(source="get_opened_role_display")
    opened_company = CompanyBriefSerializer()
    resolution = serializers.SerializerMethodField()

    def get_resolution(self, obj):
        return "" if obj.is_active else obj.resolution

    class Meta:
        model = Dispute
        fields = [
            "id", "reason", "reason_display", "description", "state", "state_display",
            "opened_role", "opened_role_display", "opened_company", "created_at", "resolution", "resolved_at",
        ]


class TripListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display")
    order = serializers.SerializerMethodField()
    carrier = serializers.SerializerMethodField()
    tractor = serializers.SerializerMethodField()
    trailer = serializers.SerializerMethodField()
    driver = serializers.SerializerMethodField()
    position = serializers.SerializerMethodField()
    eta = serializers.SerializerMethodField()

    def get_order(self, obj):
        o = obj.order
        return {"id": o.id, "number": o.number, "cargo_name": o.cargo_name,
                "from": o.loading_point.name, "to": o.unloading_point.name}

    def get_carrier(self, obj):
        return CompanyBriefSerializer(obj.carrier).data

    def get_tractor(self, obj):
        return {"plate": obj.tractor.plate, "make_model": obj.tractor.make_model}

    def get_trailer(self, obj):
        t = obj.trailer
        return {"plate": t.plate, "make_model": t.make_model, "body": t.get_body_display()} if t else None

    def get_driver(self, obj):
        d = obj.driver
        if not d:
            return None
        data = {"name": d.full_name}
        if access.sees_driver_contacts(_user(self.context), obj):
            data["phone"] = d.phone
        return data

    def _last_position(self, obj):
        bulk = _bulk(self.context, "positions")
        return bulk.get(obj.id) if bulk is not None else last_position(obj)

    def get_position(self, obj):
        # Геолокацію видно лише під час рейсу: від завантаження до вивантаження.
        if obj.status not in VISIBLE:
            return None
        p = self._last_position(obj)
        return {"lat": p.lat, "lng": p.lng, "at": p.at} if p else None

    def get_eta(self, obj):
        if obj.status == Trip.Status.IN_TRANSIT:
            p = self._last_position(obj)
            return estimate_eta(obj, p) if p else obj.eta_unloading_at
        return obj.eta_unloading_at

    class Meta:
        model = Trip
        fields = [
            "id", "ttn_number", "seq", "date", "status", "status_display", "order", "carrier",
            "tractor", "trailer", "driver", "planned_t", "loaded_t", "unloaded_t",
            "arrived_loading_at", "departed_loading_at", "arrived_unloading_at", "delivered_at",
            "position", "eta",
        ]


class TripDetailSerializer(TripListSerializer):
    ttn = serializers.SerializerMethodField()
    ttn_fixed = serializers.SerializerMethodField()
    events = TripEventSerializer(many=True)
    track = serializers.SerializerMethodField()
    remaining_km = serializers.SerializerMethodField()
    shortage_t = serializers.DecimalField(max_digits=10, decimal_places=3, read_only=True)
    route = serializers.SerializerMethodField()
    my_roles = serializers.SerializerMethodField()
    disputes = DisputeSerializer(many=True, read_only=True)
    can_open_dispute = serializers.SerializerMethodField()
    insurance = serializers.SerializerMethodField()
    idle = serializers.SerializerMethodField()

    def get_idle(self, obj):
        """Простої на завантаженні й вивантаженні. Години бачать усі учасники рейсу; ставку й суму —
        лише ті, хто бачить ціну фрахту (замовник і перевізник рейсу)."""
        data = idle_time(obj)
        if not access.sees_freight_price(_user(self.context), obj.order, obj.allocation):
            data["amount"] = None
            for key in ("loading", "unloading"):
                data[key] = {**data[key], "rate": None, "amount": None}
        return data

    def get_insurance(self, obj):
        """Страхування вантажу — з замовлення: поліс замовлення діє для кожного рейсу."""
        o = obj.order
        return {"insured": o.insured, "insured_sum": o.insured_sum, "insurer": o.insurer,
                "policy_number": o.policy_number}

    def get_my_roles(self, obj):
        from .actions import trip_roles  # тут, щоб не було циклічного імпорту
        return sorted(trip_roles(_user(self.context), obj))

    def get_can_open_dispute(self, obj):
        return (
            obj.status in Dispute.ALLOWED_TRIP_STATUSES
            and bool(self.get_my_roles(obj))
            and not any(d.is_active for d in obj.disputes.all())
            and access.can(_user(self.context), perm.TRIPS)
        )

    def get_route(self, obj):
        o = obj.order
        return {
            "from": PointBriefSerializer(o.loading_point).data,
            "to": PointBriefSerializer(o.unloading_point).data,
            "distance_km": o.distance_km,
        }

    def get_ttn(self, obj):
        return obj.ttn

    def get_ttn_fixed(self, obj):
        return obj.ttn_data is not None

    def get_track(self, obj):
        if obj.status not in VISIBLE:
            return []
        return [[p.lat, p.lng] for p in obj.positions.order_by("at")]

    def get_remaining_km(self, obj):
        return remaining_km(obj) if obj.status in VISIBLE else None

    class Meta(TripListSerializer.Meta):
        fields = TripListSerializer.Meta.fields + [
            "loading_ticket", "unloading_ticket", "shortage_t", "ttn", "ttn_fixed", "events",
            "track", "remaining_km", "route", "my_roles", "damage_note",
            "signed_shipper_at", "signed_driver_at", "signed_consignee_at", "disputes", "can_open_dispute",
            "insurance", "idle",
        ]


class MarketOrderSerializer(OrderListSerializer):
    """Р-1. Відкрите замовлення для перевізника: бюджет як орієнтир, лише власна пропозиція."""

    budget_rate = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    # Умови простою для пропозиції: перевізник бачить їх до того, як погодиться
    loading_idle_rate = serializers.DecimalField(max_digits=8, decimal_places=2, read_only=True)
    unloading_idle_rate = serializers.DecimalField(max_digits=8, decimal_places=2, read_only=True)
    free_trips = serializers.SerializerMethodField()
    my_offers = serializers.SerializerMethodField()

    def get_free_trips(self, obj) -> int:
        return max(obj.planned_trips - self.get_allocated_trips(obj), 0)

    def get_my_offers(self, obj):
        bulk = _bulk(self.context, "my_offers")
        if bulk is not None:
            offers = bulk.get(obj.id, [])
        else:
            ids = access.company_ids(_user(self.context))
            offers = obj.offers.filter(carrier_id__in=ids).select_related("carrier")
        return OfferSerializer(offers, many=True, context=self.context).data

    class Meta(OrderListSerializer.Meta):
        fields = OrderListSerializer.Meta.fields + ["free_trips", "my_offers"]
