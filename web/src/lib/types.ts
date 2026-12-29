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
  /** Позначка «має право підпису» (логіст підписує договір-заявку лише з нею). */
  can_sign?: boolean;
  /** Компанія з однієї працюючої людини: можна все, незалежно від посади. */
  solo?: boolean;
  /** Права за посадою (server/companies/roles.py). */
  permissions?: Partial<Record<Permission, boolean>>;
};

/** Дії, право на які залежить від посади (docs/roles-draft.md). */
export type Permission =
  | "orders" | "offers" | "decide" | "sign" | "review" | "trips" | "trip_cancel" | "money" | "reserve"
  | "fleet" | "points" | "documents" | "requisites" | "team";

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

/** Точка коротко (у замовленні, на ринку). verified — перевірена оператором; інакше показуємо «не перевірено». */
export type PointBrief = { id: number; name: string; address: string; lat: number; lng: number; hours: string; verified: boolean };

export type Progress = {
  delivered_t: number;
  delivered_trips: number;
  active_trips: number;
  planned_trips: number;
  percent: number;
};

export type Role = "customer" | "carrier" | "shipper" | "consignee";

/** Рейтинг перевізника: середня оцінка відгуків (1–5, до десятих) і кількість відгуків. */
export type CarrierRating = { average: number | null; count: number };

/** Страхування вантажу замовлення (поки вручну; справжнє — через integrations.insurance). */
export type Insurance = {
  insured: boolean;
  insured_sum: number | null;
  insurer: string;
  policy_number: string;
};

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
  /** Примітки до точок саме в цьому замовленні (ворота, контакт на це замовлення). */
  loading_point_note: string;
  unloading_point_note: string;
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
} & IdleTerms & Insurance;

/** Умови простою замовлення — окремо для завантаження й вивантаження. Безкоштовний час, год;
 * ставка понад норму, грн/год (0 — не оплачується; null — не видно: відправник, одержувач). */
export type IdleTerms = {
  loading_free_hours: number;
  loading_idle_rate: number | null;
  unloading_free_hours: number;
  unloading_idle_rate: number | null;
};

export type Allocation = {
  id: number;
  carrier: CompanyBrief;
  carrier_rating: CarrierRating;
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
  carrier_rating: CarrierRating;
  rate: number;
  trips: number;
  comment: string;
  status: string;
  status_display: string;
  created_at: string;
};

/** Закриття замовлення: коли й чому закрито; замовнику — чи можна завершити або скасувати. */
export type OrderClosing = {
  closed_at: string | null;
  reason: string;
  /** Завершилось само: доставлено обсяг або всі рейси за договорами. */
  auto: boolean;
  can_complete?: boolean;
  can_cancel?: boolean;
  blockers?: string[];
  tolerance_percent?: number;
};

export type OrderDetail = Order & { allocations: Allocation[]; offers: Offer[]; notes: string; closing: OrderClosing };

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
  has_photo: boolean;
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

/** Простій на одній точці. over_hours — понад норму (повними чвертями години); null, поки машина ще на точці. */
export type IdlePoint = {
  /** Норма цієї точки: безкоштовний час, год, і ставка, грн/год (null — не видно). */
  free_hours: number;
  rate: number | null;
  arrived_at: string | null;
  departed_at: string | null;
  stay_min: number | null;
  elapsed_min: number | null;
  over_hours: number | null;
  amount: number | null;
};

/** Простої рейсу. Ставки й суми — null для тих, хто не бачить ціни фрахту. final — обидва простої відомі. */
export type Idle = {
  loading: IdlePoint;
  unloading: IdlePoint;
  over_hours: number;
  amount: number | null;
  final: boolean;
};

/** Спір за рейсом (ОП-3). resolution — порожньо, доки оператор не ухвалив рішення. */
export type Dispute = {
  id: number;
  reason: "shortage" | "damage" | "delay" | "documents" | "other";
  reason_display: string;
  description: string;
  state: "open" | "review" | "resolved" | "rejected";
  state_display: string;
  opened_role: Role;
  opened_role_display: string;
  opened_company: CompanyBrief;
  created_at: string;
  resolution: string;
  resolved_at: string | null;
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
  my_roles: Role[];
  damage_note: string;
  signed_shipper_at: string | null;
  signed_driver_at: string | null;
  signed_consignee_at: string | null;
  disputes: Dispute[];
  can_open_dispute: boolean;
  insurance: Insurance;
  idle: Idle;
};

/** Реквізити сторони рахунку. configured=false — не заповнено IBAN чи банк (для платформи — щось із реквізитів). */
export type InvoiceParty = {
  name: string;
  code: string;
  address: string;
  iban: string;
  bank: string;
  vat_number: string;
  vat_payer: boolean;
  configured: boolean;
};

export type InvoiceKind = "freight" | "commission";

export type InvoiceBrief = {
  id: number;
  kind: InvoiceKind;
  kind_display: string;
  number: string;
  date: string;
  total: number;
  issuer: string;
};

/** Рахунки рейсу, які бачить користувач. available=false — рейс ще не доставлено. */
export type TripInvoices = { available: boolean; kinds: InvoiceKind[]; invoices: InvoiceBrief[] };

export type InvoiceLine = { description: string; quantity: number; unit: string; price: number; total: number };

export type InvoiceDoc = {
  id: number;
  kind: InvoiceKind;
  kind_display: string;
  number: string;
  date: string;
  issuer: InvoiceParty;
  issuer_is_platform: boolean;
  payer: InvoiceParty;
  trip: { id: number; ttn_number: string; order_id: number; order_number: number };
  contract_number: string;
  description: string;
  quantity: number;
  unit: string;
  price: number;
  /** Рядки рахунку: послуга і, якщо є, простій понад норму. */
  lines: InvoiceLine[];
  total: number;
  vat: number;
  vat_payer: boolean;
  total_in_words: string;
  vat_in_words: string;
  created_at: string;
};

export type Review = {
  id: number;
  rating: number;
  comment: string;
  created_at: string;
  updated_at: string;
  editable_until: string;
  cargo_name: string;
  /** Відповідь перевізника (одна на відгук) або null */
  reply: { text: string; created_at: string } | null;
  // лише замовнику-автору й самому перевізнику
  customer?: string;
  ttn_number?: string;
  trip_id?: number;
};

export type TripReviewState = {
  review: Review | null;
  can_write: boolean;
  can_edit: boolean;
  is_customer: boolean;
  /** Перевізник рейсу може відповісти на відгук (ще не відповідав) */
  can_reply: boolean;
  rating: CarrierRating;
};

export type CarrierReviews = {
  carrier: { id: number; title: string };
  rating: CarrierRating;
  /** Це відгуки про мою компанію: можна відповідати */
  can_reply: boolean;
  reviews: Review[];
};

type VehicleBase = {
  id: number;
  carrier: number;
  make_model: string;
  plate: string;
  year: number | null;
  reg_cert_number: string;
  has_reg_cert_scan: boolean;
  ownership: string;
  ownership_display: string;
  ownership_doc: string;
  ownership_valid_to: string | null;
  has_ownership_scan: boolean;
  is_active: boolean;
};

export type Tractor = VehicleBase & {
  vin: string;
  driver_today: { id: number; name: string } | null;
  trailer_today: { id: number; plate: string; body: string; body_code: string; capacity_t: number } | null;
};

export type Trailer = VehicleBase & {
  kind: string;
  kind_display: string;
  body: string;
  body_display: string;
  capacity_t: number;
  volume_m3: number | null;
  vin: string;
};

export type Driver = {
  id: number;
  carrier: number;
  last_name: string;
  first_name: string;
  middle_name: string;
  full_name: string;
  phone: string;
  license_number: string;
  license_categories: string;
  categories: string[];
  license_valid_to: string;
  has_license_scan: boolean;
  medical_valid_to: string | null;
  is_active: boolean;
  app_access: { active: boolean; created_at: string; last_seen_at: string | null } | null;
};

export type DriverAssignment = {
  id: number;
  tractor: number;
  tractor_plate: string;
  driver: number;
  driver_name: string;
  date_from: string;
  date_to: string | null;
  note: string;
};

export type TrailerCoupling = {
  id: number;
  tractor: number;
  tractor_plate: string;
  trailer: number;
  trailer_plate: string;
  date_from: string;
  date_to: string | null;
  note: string;
};

/** Графік роботи точки: день тижня → проміжки «з — по» ("08:00"); день без проміжків — вихідний. */
export type Schedule = Partial<Record<"mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun", [string, string][]>>;

/** Одиниця КАТОТТГ: область, район, громада, населений пункт. */
export type Territory = {
  id: number;
  code: string;
  name: string;
  category: string;
  level: number;
  label: string;
  full_label: string;
  is_demo: boolean;
};

/** Точка спільного довідника (Д-1). company — власник складу (може бути порожнім). */
export type Point = {
  id: number;
  company: number | null;
  owner_name: string;
  added_by: number | null;
  name: string;
  kind: string;
  kind_display: string;
  use: string;
  use_display: string;
  settlement: number | null;
  settlement_label: string;
  oblast: { id: number; label: string } | null;
  street: string;
  building: string;
  address: string;
  lat: number;
  lng: number;
  maps_url: string;
  entrance_note: string;
  hours: string;
  schedule: Schedule;
  throughput_per_hour: number | null;
  queue_mode: string;
  queue_mode_display: string;
  ramps: number;
  has_scales: boolean;
  scales_max_t: number | null;
  contact_name: string;
  contact_phone: string;
  queue_required: boolean;
  is_active: boolean;
  verification: string;
  verification_display: string;
  verified: boolean;
  verified_at: string | null;
  title_doc_kind: string;
  /** null — не власник (скан бачить лише власник). */
  has_title_doc_scan: boolean | null;
  can_edit: boolean;
  is_owner: boolean;
  is_mine: boolean;
  /** Як компанія пов'язана з точкою: added — додала, order — через замовлення, manual — додала до своїх, owner. */
  my_link: string | null;
  my_claim: { status: string; status_display: string; decision_note: string } | null;
  /** Нових пропозицій виправлення (лише для того, хто може змінювати). */
  open_corrections: number | null;
};

export type PointDuplicate = {
  id: number;
  name: string;
  address: string;
  lat: number;
  lng: number;
  verified: boolean;
  owner_name: string;
  reason: "address" | "near";
  reason_display: string;
};

export type PointCorrection = {
  id: number;
  point: number;
  company_name: string;
  text: string;
  status: string;
  status_display: string;
  reply: string;
  created_at: string;
  resolved_at: string | null;
};

/** Публічне посилання на трекінг рейсу для стороннього складу (П-6). */
/** Посилання на трекінг (П-6): діюче посилання, до коли діє (null — рейс триває), чи можна створити й відкликати. */
export type TripShare = { path: string | null; expires_at: string | null; can_share: boolean; can_revoke: boolean };

/** Контрагент (С-5): компанія зі спільними угодами. Лише реквізити для партнера, без IBAN. */
export type Counterparty = {
  id: number;
  title: string;
  code: string;
  phone: string;
  accreditation: number;
  accreditation_display: string;
  roles: { code: Role; label: string }[];
  orders_count: number;
  trips_count: number;
  last_trip: string | null;
  rating: CarrierRating | null;
};

export type CounterpartyDetail = Counterparty & {
  legal_address: string;
  email: string;
  platform_roles: string[];
  reviews_visible: boolean;
  orders: {
    id: number;
    number: number;
    cargo_name: string;
    total_t: number;
    date_from: string;
    date_to: string;
    status: string;
    status_display: string;
    can_open: boolean;
  }[];
  trips: { id: number; ttn_number: string; date: string; status: string; status_display: string; order_number: number | null }[];
};

/** Публічна сторінка трекінгу за посиланням (П-6): без цін і даних водія. */
export type PublicTracking = {
  ttn: string;
  status: string;
  status_label: string;
  visible: boolean;
  cargo: string;
  carrier: string;
  tractor: string;
  trailer: string;
  from: { name: string; lat: number; lng: number };
  to: { name: string; lat: number; lng: number; address: string };
  track: [number, number][];
  eta: string | null;
  remaining_km: number | null;
  events: { at: string; text: string }[];
};
