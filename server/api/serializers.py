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
from trips.models import Dispute, SiteReport, Trip, TripEvent, carrier_rating, order_progress
from trips.models import shortage_dispute_hours, shortage_dispute_until  # строк спору про недостачу (хвиля 4)
from trips.services import completion_state, idle_time, loading_delay_since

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
        "archived_at",  # автопарк і водій: оператор архівував після продажу (fleet/transfer.py)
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
        # карта: координати й відгуки — центр одиниці з OpenStreetMap (радіус на ринку)
        fields = ["id", "code", "name", "category", "level", "label", "full_label", "is_demo", "lat", "lng"]


class PointSerializer(serializers.ModelSerializer):
    """Точка спільного довідника. Контекст: company_ids — компанії користувача (що можна змінювати),
    contacts — чи показувати контакт (лише акредитованим; свої точки — завжди)."""

    kind_display = serializers.CharField(source="get_kind_display")
    use_display = serializers.CharField(source="get_use_display")
    flows = serializers.SerializerMethodField()  # два потоки черги: «Приймання» й «Відвантаження»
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

    def get_flows(self, obj):
        from queues import services as queue_services

        return {side: queue_services.flow_public(obj, side) for side in ("unloading", "loading")}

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
            "lat", "lng", "maps_url", "entrance_note", "hours", "schedule", "flows",
            "ramps", "has_scales", "scales_max_t", "contact_name", "contact_phone", "is_active",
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
        # власний транспорт: ставки й суми фрахту немає
        return not obj.own_fleet and access.sees_freight_price(_user(self.context), obj.order, obj)

    def get_rate(self, obj):
        return obj.rate if self._price_ok(obj) else None

    def get_amount(self, obj):
        return obj.amount if self._price_ok(obj) else None

    # власний транспорт (рішення 30.12.2026): позначка й скільки рейсів уже заплановано
    used_trips = serializers.IntegerField(read_only=True)
    # узгодження договору (хвиля 5): є непогоджена пропозиція змін; період завантаження за договором
    negotiating = serializers.SerializerMethodField()
    date_from = serializers.DateField(read_only=True)
    date_to = serializers.DateField(read_only=True)

    def get_negotiating(self, obj) -> bool:
        return any(r.status == "proposed" for r in obj.revisions.all())

    class Meta:
        model = Allocation
        fields = [
            "id", "carrier", "carrier_rating", "trips", "volume_t", "rate", "amount",
            "contract_number", "contract_status", "contract_status_display", "signed_at",
            "own_fleet", "used_trips",  # власний транспорт
            "negotiating", "date_from", "date_to",  # узгодження договору (хвиля 5)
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
    # компенсації (задача 2.7)
    loss_norm_percent = serializers.DecimalField(max_digits=5, decimal_places=3, read_only=True)
    freight_weight_display = serializers.CharField(source="get_freight_weight_display", read_only=True)
    vat_rate_display = serializers.CharField(source="get_vat_rate_display", read_only=True)
    ttn_vat_rate = serializers.CharField(read_only=True)  # з урахуванням «відправник — не платник ПДВ»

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
        return [a.carrier_label for a in access.visible_allocations(_user(self.context), obj)]  # власний транспорт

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
            "idle_run_percent", "loading_point_note", "unloading_point_note",
            # компенсації (задача 2.7): норма убутку, похибка ваг, вага для фрахту
            "natural_loss_percent", "loss_norm_percent", "scale_tolerance_percent", "freight_weight",
            "freight_weight_display",
            # години вікна завантаження (хвиля 4)
            "loading_time_from", "loading_time_to", "loading_window_display",
            # ставка ПДВ вантажу (хвиля 5)
            "vat_rate", "vat_rate_display", "ttn_vat_rate",
        ]


class OrderDetailSerializer(OrderListSerializer):
    allocations = serializers.SerializerMethodField()
    offers = serializers.SerializerMethodField()
    notes = serializers.SerializerMethodField()

    def get_allocations(self, obj):
        return AllocationSerializer(
            access.visible_allocations(_user(self.context), obj).prefetch_related("revisions"),  # узгодження
            many=True, context=self.context,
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
        fields = ["id", "kind", "kind_display", "status", "at", "note", "delay_min", "has_photo", "air_alert"]

    def get_has_photo(self, obj) -> bool:
        # Сам файл віддає лише захищений маршрут api:trip-event-photo.
        return bool(obj.photo)


class DisputeSerializer(serializers.ModelSerializer):
    """Спір бачать усі учасники рейсу. Хто саме відкрив — лише компанія й роль; чернетку рішення
    оператора не показуємо, доки рішення не ухвалено. Суми (вимога, рішення) — тим, хто бачить ціну
    фрахту (замовник і перевізник, посади з доступом до сум), і компанії, що вимогу заявила. can_* — що може поточний користувач."""

    reason_display = serializers.CharField(source="get_reason_display")
    state_display = serializers.CharField(source="get_state_display")
    opened_role_display = serializers.CharField(source="get_opened_role_display")
    opened_company = CompanyBriefSerializer()
    respondent_role = serializers.CharField(read_only=True)
    respondent_company = serializers.SerializerMethodField()
    response_display = serializers.CharField(source="get_response_display")
    escalation_reason_display = serializers.CharField(source="get_escalation_reason_display")
    responded_company = serializers.SerializerMethodField()
    objected_company = serializers.SerializerMethodField()
    resolution = serializers.SerializerMethodField()
    claim_amount = serializers.SerializerMethodField()
    decision_amount = serializers.SerializerMethodField()
    is_active = serializers.BooleanField(read_only=True)
    attachments = serializers.SerializerMethodField()
    actions = serializers.SerializerMethodField()

    def _roles(self, obj) -> set:
        from .actions import trip_roles  # тут, щоб не було циклічного імпорту
        cache = self.context.setdefault("_dispute_roles", {})
        if obj.trip_id not in cache:
            cache[obj.trip_id] = trip_roles(_user(self.context), obj.trip)
        return cache[obj.trip_id]

    def _sees_amounts(self, obj) -> bool:
        user = _user(self.context)
        if obj.opened_company_id in access.company_ids(user):
            return True
        return access.sees_freight_price(user, obj.trip.order, obj.trip.allocation)

    def get_respondent_company(self, obj):
        return CompanyBriefSerializer(obj.respondent_company).data

    def get_responded_company(self, obj):
        return str(obj.responded_company) if obj.responded_company_id else None

    def get_objected_company(self, obj):
        return str(obj.objected_company) if obj.objected_company_id else None

    def get_resolution(self, obj):
        return obj.resolution if obj.decided_at else ""

    def get_claim_amount(self, obj):
        return obj.claim_amount if self._sees_amounts(obj) else None

    def get_decision_amount(self, obj):
        return obj.decision_amount if obj.decided_at and self._sees_amounts(obj) else None

    def get_attachments(self, obj):
        return [{"id": a.id, "name": a.filename, "company": str(a.company), "created_at": a.created_at,
                 "url": f"/api/dispute-files/{a.id}/"} for a in obj.attachments.all()]

    def get_actions(self, obj):
        user = _user(self.context)
        roles = self._roles(obj)
        writable = access.can(user, perm.TRIPS) and access.blocked_company(user) is None
        money_ok = access.sees_money(user) or not (obj.claim_amount or obj.decision_amount)
        S = Dispute.State
        contract = roles & {access.CUSTOMER, access.CARRIER}
        accepted = {access.CUSTOMER: obj.customer_accepted_at, access.CARRIER: obj.carrier_accepted_at}
        return {
            "respond": writable and money_ok and obj.state == S.OPEN and obj.respondent_role in roles,
            "escalate": writable and obj.state == S.OPEN and bool(contract | (roles & {obj.opened_role})),
            "accept": writable and money_ok and obj.state == S.DECIDED
            and any(not accepted[r] for r in contract),
            "object": writable and money_ok and obj.state == S.DECIDED and bool(contract),
        }

    class Meta:
        model = Dispute
        fields = [
            "id", "reason", "reason_display", "description", "state", "state_display", "is_active",
            "opened_role", "opened_role_display", "opened_company", "created_at",
            "claim_amount", "claim_computed", "response_due_at",
            "respondent_role", "respondent_company", "response", "response_display", "response_text",
            "responded_company", "responded_at", "escalated_at", "escalation_reason", "escalation_reason_display",
            "resolution", "decision_amount", "decision_rejects", "decided_at", "acceptance_due_at",
            "customer_accepted_at", "carrier_accepted_at", "objection_text", "objected_company", "objected_at",
            "resolved_at", "attachments", "actions",
        ]


class SiteReportSerializer(serializers.ModelSerializer):
    """Повідомлення складу. Автора (компанію) скарги «машина не відповідає ТТН» перевізник не бачить."""

    kind_display = serializers.CharField(source="get_kind_display")
    reason_display = serializers.CharField(source="get_reason_display")
    where = serializers.SerializerMethodField()
    author = serializers.SerializerMethodField()
    has_photo = serializers.SerializerMethodField()

    def get_where(self, obj) -> str:
        return "на завантаженні" if obj.role == SiteReport.Role.SHIPPER else "на вивантаженні"

    def get_author(self, obj):
        if not access.sees_site_report_author(_user(self.context), obj):
            return None
        return {"company": CompanyBriefSerializer(obj.company).data, "role_display": obj.get_role_display()}

    def get_has_photo(self, obj) -> bool:
        return bool(obj.photo)

    class Meta:
        model = SiteReport
        fields = ["id", "kind", "kind_display", "reason", "reason_display", "note", "ready_at", "where",
                  "author", "has_photo", "created_at", "reviewed_at"]


class TripListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display")
    order = serializers.SerializerMethodField()
    carrier = serializers.SerializerMethodField()
    tractor = serializers.SerializerMethodField()
    trailer = serializers.SerializerMethodField()
    driver = serializers.SerializerMethodField()
    position = serializers.SerializerMethodField()
    eta = serializers.SerializerMethodField()
    pending_changes = serializers.SerializerMethodField()

    def get_pending_changes(self, obj) -> int:
        """Запити на зміну рейсу, що чекають відповіді (бейдж у списку рейсів)."""
        bulk = _bulk(self.context, "pending_changes")
        if bulk is not None:
            return bulk.get(obj.id, 0)
        return obj.change_requests.filter(state="pending").count()

    def get_order(self, obj):
        o = obj.order
        return {"id": o.id, "number": o.number, "cargo_name": o.cargo_name,
                "from": obj.cur_loading_point.name, "to": obj.cur_unloading_point.name}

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
        # ПІБ — усім учасникам; телефон — перевізнику й замовнику; посвідчення — лише перевізнику
        user = _user(self.context)
        data = {"name": d.full_name}
        if access.sees_driver_contacts(user, obj):
            data["phone"] = d.phone
        if access.sees_driver_license(user, obj):
            data["license"] = d.license_number
        return data

    def _last_position(self, obj):
        bulk = _bulk(self.context, "positions")
        return bulk.get(obj.id) if bulk is not None else last_position(obj)

    def _sees_map(self, obj) -> bool:
        """Геолокацію видно лише під час рейсу (від завантаження до вивантаження) і не відправнику,
        від якого машина вже виїхала (хвиля Д-1)."""
        return obj.status in VISIBLE and access.sees_trip_position(_user(self.context), obj)

    def get_position(self, obj):
        if not self._sees_map(obj):
            return None
        p = self._last_position(obj)
        return {"lat": p.lat, "lng": p.lng, "at": p.at} if p else None

    disputes_open = serializers.IntegerField(source="open_disputes", read_only=True)
    incident = serializers.SerializerMethodField()

    def get_incident(self, obj):
        """Позначка «Інцидент» (ДТП, поломка): поки вона стоїть, час прибуття не рахується."""
        if obj.incident_since is None or obj.status in (Trip.Status.DELIVERED, Trip.Status.CANCELLED):
            return None
        return {"since": obj.incident_since, "note": obj.incident_note}

    def get_eta(self, obj):
        if obj.incident_since is not None:
            return None  # інцидент: ETA призупинено, показуємо «інцидент з …»
        if not access.sees_trip_position(_user(self.context), obj):
            return None
        if obj.status == Trip.Status.IN_TRANSIT:
            p = self._last_position(obj)
            return estimate_eta(obj, p, self.context.setdefault("_road_routes", {})) if p else obj.eta_unloading_at
        return obj.eta_unloading_at

    class Meta:
        model = Trip
        fields = [
            "id", "ttn_number", "seq", "date", "status", "status_display", "order", "carrier",
            "tractor", "trailer", "driver", "planned_t", "loaded_t", "unloaded_t",
            "arrived_loading_at", "departed_loading_at", "arrived_unloading_at", "delivered_at",
            "position", "eta", "disputes_open", "incident", "pending_changes",
            "own_fleet",  # власний транспорт: без договору, рахунків і плати платформи
            "platform_code",  # хвиля 5: внутрішній код платформи для пошуку й QR
        ]


class TripDetailSerializer(TripListSerializer):
    ttn = serializers.SerializerMethodField()
    ttn_fixed = serializers.SerializerMethodField()
    events = serializers.SerializerMethodField()
    site_reports = serializers.SerializerMethodField()
    track = serializers.SerializerMethodField()
    remaining_km = serializers.SerializerMethodField()
    shortage_t = serializers.DecimalField(max_digits=10, decimal_places=3, read_only=True)
    route = serializers.SerializerMethodField()
    my_roles = serializers.SerializerMethodField()
    disputes = serializers.SerializerMethodField()
    can_open_dispute = serializers.SerializerMethodField()
    dispute_reasons = serializers.SerializerMethodField()
    disputed_amount = serializers.SerializerMethodField()
    can_clear_incident = serializers.SerializerMethodField()
    shortage_dispute = serializers.SerializerMethodField()  # строк спору про недостачу (хвиля 4)

    def get_disputes(self, obj):
        items = obj.disputes.select_related("opened_company", "responded_company", "objected_company") \
            .prefetch_related("attachments__company")
        return DisputeSerializer(items, many=True, context=self.context).data

    def get_dispute_reasons(self, obj):
        """Причини, з яких можна відкрити новий спір: з тієї самої причини двох відкритих не буває;
        недостача — лише протягом SHORTAGE_DISPUTE_HOURS після приймання (хвиля 4)."""
        busy = {d.reason for d in obj.disputes.all() if d.is_active}
        if self._shortage_expired(obj):
            busy.add(Dispute.Reason.SHORTAGE)
        return [{"value": v, "label": label} for v, label in Dispute.Reason.choices if v not in busy]

    # --- Строк спору про недостачу (хвиля 4): підказка «до коли» і чесна відмова після ---
    def _shortage_expired(self, obj) -> bool:
        until = shortage_dispute_until(obj)
        return until is not None and timezone.now() > until

    def get_shortage_dispute(self, obj):
        """{until, hours, expired} — до коли можна відкрити спір про недостачу; None до приймання вантажу."""
        until = shortage_dispute_until(obj)
        if until is None:
            return None
        return {"until": until, "hours": shortage_dispute_hours(), "expired": timezone.now() > until}

    def get_disputed_amount(self, obj):
        """Заморожено за відкритими спорами (сума вимог) — лише тим, хто бачить ціну фрахту."""
        if not obj.open_disputes or not access.sees_freight_price(_user(self.context), obj.order, obj.allocation):
            return None
        return obj.disputed_amount

    def get_can_clear_incident(self, obj):
        user = _user(self.context)
        return (obj.incident_since is not None and access.CARRIER in set(self.get_my_roles(obj))
                and access.can(user, perm.TRIPS) and access.blocked_company(user) is None)
    insurance = serializers.SerializerMethodField()
    idle = serializers.SerializerMethodField()

    def get_idle(self, obj):
        """Простої на завантаженні й вивантаженні. Години бачать усі учасники рейсу; ставку й суму —
        лише ті, хто бачить ціну фрахту (замовник і перевізник рейсу)."""
        data = idle_time(obj, with_alerts=True)
        # Від коли простій на завантаженні — з вини відправника (він зафіксував «Затримка відвантаження»)
        data["loading"] = {**data["loading"], "shipper_fault_since": loading_delay_since(obj)}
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
        roles = set(self.get_my_roles(obj))
        if obj.own_fleet:  # власний транспорт: спір — лише від відправника чи одержувача
            roles &= {access.SHIPPER, access.CONSIGNEE}
        return (
            obj.status in Dispute.ALLOWED_TRIP_STATUSES
            and bool(roles)
            and bool(self.get_dispute_reasons(obj))
            and access.can(_user(self.context), perm.TRIPS)
        )

    def get_route(self, obj):
        from points.routes import road_route

        o = obj.order
        lp, up = obj.cur_loading_point, obj.cur_unloading_point  # з урахуванням переїзду й переадресації
        road = road_route(lp, up)  # маршрут дорогами (OpenRouteService); немає сервісу — None
        return {
            "from": PointBriefSerializer(lp).data,
            "to": PointBriefSerializer(up).data,
            "distance_km": round(road.km) if road else o.distance_km,
            "road_path": road.path if road else [],
        }

    def get_events(self, obj):
        events = access.visible_events(_user(self.context), obj, obj.events.all())
        return TripEventSerializer(events, many=True, context=self.context).data

    def get_site_reports(self, obj):
        return SiteReportSerializer(access.visible_site_reports(_user(self.context), obj), many=True,
                                    context=self.context).data

    def get_ttn(self, obj):
        """ТТН. Номер посвідчення водія — перевізнику завжди; іншим — лише в зафіксованій ТТН (після
        завантаження), бо цей документ із номером посвідчення за формою підписують і отримують усі сторони."""
        ttn = obj.ttn
        if obj.ttn_data is None and not access.sees_driver_license(_user(self.context), obj):
            ttn = {**ttn, "driver": {**ttn["driver"], "license": ""}}
        return ttn

    def get_ttn_fixed(self, obj):
        return obj.ttn_data is not None

    def get_track(self, obj):
        if not self._sees_map(obj):
            return []
        return [[p.lat, p.lng] for p in obj.positions.order_by("at")]

    def get_remaining_km(self, obj):
        return remaining_km(obj) if self._sees_map(obj) else None

    class Meta(TripListSerializer.Meta):
        fields = TripListSerializer.Meta.fields + [
            "loading_ticket", "unloading_ticket", "shortage_t", "ttn", "ttn_fixed", "events",
            "track", "remaining_km", "route", "my_roles", "damage_note",
            "signed_shipper_at", "signed_driver_at", "signed_consignee_at", "disputes", "can_open_dispute",
            "dispute_reasons", "disputed_amount", "can_clear_incident", "insurance", "idle", "site_reports",
            "shortage_dispute",
        ]


class MarketOrderSerializer(OrderListSerializer):
    """Р-1. Відкрите замовлення для перевізника: бюджет як орієнтир, лише власна пропозиція."""

    budget_rate = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    # Умови простою для пропозиції: перевізник бачить їх до того, як погодиться
    loading_idle_rate = serializers.DecimalField(max_digits=8, decimal_places=2, read_only=True)
    unloading_idle_rate = serializers.DecimalField(max_digits=8, decimal_places=2, read_only=True)
    free_trips = serializers.SerializerMethodField()
    my_offers = serializers.SerializerMethodField()
    # карта: координати й відгуки — рейтинг замовника за відгуками перевізників (None — не видно)
    customer_rating = serializers.SerializerMethodField()

    def get_customer_rating(self, obj):
        bulk = _bulk(self.context, "customer_ratings")
        if bulk is not None:
            return bulk.get(obj.customer_id)
        from trips.models import customer_rating
        from .customer_review_views import can_see_customer_reviews
        user = _user(self.context)
        return customer_rating(obj.customer_id) if can_see_customer_reviews(user, obj.customer) else None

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
        fields = OrderListSerializer.Meta.fields + ["free_trips", "my_offers", "customer_rating"]
