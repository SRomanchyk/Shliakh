/** Форми даних, які віддає API Django (server/api/serializers.py). */

export type CompanyBrief = { id: number; title: string; code: string };

export type Company = CompanyBrief & {
  legal_form: string;
  name: string;
  is_vat_payer: boolean;
  vat_number: string;
  legal_address: string;
  phone: string;
  email: string;
  iban: string;
  bank_name: string;
  is_customer: boolean;
  is_carrier: boolean;
  is_shipper: boolean;
  is_consignee: boolean;
  roles: string[];
  accreditation: number;
  accreditation_display: string;
};

export type Membership = {
  company: Company;
  position: string;
  position_display: string;
  is_admin: boolean;
};

export type Me = {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  memberships: Membership[];
};

export type DemoUser = {
  email: string;
  name: string;
  position: string;
  company: string;
  roles: string[];
};

export type PointBrief = { id: number; name: string; address: string; lat: number; lng: number; hours: string };

export type Progress = {
  delivered_t: number;
  delivered_trips: number;
  active_trips: number;
  planned_trips: number;
  percent: number;
};

export type Role = "customer" | "carrier" | "shipper" | "consignee";

export type Order = {
  id: number;
  number: number;
  status: string;
  status_display: string;
  customer: CompanyBrief;
  shipper: CompanyBrief;
  consignee: CompanyBrief;
  loading_point: PointBrief;
  unloading_point: PointBrief;
  cargo_type: string;
  cargo_name: string;
  cargo_price_per_t: number | null;
  packaging: string;
  accompanying_docs: string;
  total_t: number;
  trip_t: number;
  body: string;
  body_display: string;
  temperature: string;
  date_from: string;
  date_to: string;
  rate_unit: "per_t" | "per_trip";
  rate_unit_display: string;
  budget_rate: number | null;
  distance_km: number | null;
  planned_trips: number;
  allocated_trips: number;
  progress: Progress;
  my_roles: Role[];
  carriers: string[];
};

export type Allocation = {
  id: number;
  carrier: CompanyBrief;
  trips: number;
  volume_t: number;
  rate: number | null;
  amount: number | null;
  contract_number: string;
  contract_status: string;
  contract_status_display: string;
  signed_at: string | null;
};

export type Offer = {
  id: number;
  carrier: CompanyBrief;
  rate: number;
  trips: number;
  comment: string;
  status: string;
  status_display: string;
  created_at: string;
};

export type OrderDetail = Order & { allocations: Allocation[]; offers: Offer[]; notes: string };

export type Trip = {
  id: number;
  ttn_number: string;
  seq: number;
  date: string;
  status: string;
  status_display: string;
  order: { id: number; number: number; cargo_name: string; from: string; to: string };
  carrier: CompanyBrief;
  tractor: { plate: string; make_model: string };
  trailer: { plate: string; make_model: string; body: string } | null;
  driver: { name: string; phone?: string } | null;
  planned_t: number;
  loaded_t: number | null;
  unloaded_t: number | null;
  arrived_loading_at: string | null;
  departed_loading_at: string | null;
  arrived_unloading_at: string | null;
  delivered_at: string | null;
  position: { lat: number; lng: number; at: string } | null;
  eta: string | null;
};

export type TripEvent = {
  id: number;
  kind: string;
  kind_display: string;
  status: string;
  at: string;
  note: string;
  delay_min: number | null;
};

type TtnCompany = { name: string; code: string; address: string };

export type Ttn = {
  number: string;
  date: string;
  vehicle: { tractor: string; trailer: string; transport_kind: string };
  carrier: TtnCompany;
  driver: { name: string; license: string };
  customer: TtnCompany;
  shipper: TtnCompany;
  consignee: TtnCompany;
  loading_point: string;
  unloading_point: string;
  cargo: {
    name: string;
    unit: string;
    quantity: string;
    price_per_t: string;
    sum: string;
    packaging: string;
    accompanying_docs: string;
  };
};

export type TripDetail = Trip & {
  loading_ticket: string;
  unloading_ticket: string;
  shortage_t: number | null;
  ttn: Ttn;
  ttn_fixed: boolean;
  events: TripEvent[];
  track: [number, number][];
  remaining_km: number | null;
  route: { from: PointBrief; to: PointBrief; distance_km: number | null };
};
