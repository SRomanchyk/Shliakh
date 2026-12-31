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
} & IdleTerms & Insurance & CompensationTerms & LoadingHours & OrderVat;

/** Хвиля 5: ставка ПДВ вантажу в замовленні ("20", "14", "7", "0", "none" — без ПДВ); ttn_vat_rate — що піде в ТТН
 *  (відправник — не платник ПДВ → "none"). */
export type OrderVat = { vat_rate: string; vat_rate_display: string; ttn_vat_rate: string };

/** Хвиля 4: години вікна завантаження («з 08:00 до 14:00»); null — у години роботи точки.
 *  loading_window_display — період і години одним рядком. */
export type LoadingHours = {
  loading_time_from: string | null;
  loading_time_to: string | null;
  loading_window_display: string;
};

/** Компенсації недовозу (задача 2.7): норма убутку (null — з довідника), чинна норма, похибка ваг, %;
 *  за якою вагою фрахт за тонну. */
export type CompensationTerms = {
  natural_loss_percent: number | null;
  loss_norm_percent: number;
  scale_tolerance_percent: number;
  freight_weight: "min" | "unloaded" | "loaded";
  freight_weight_display: string;
};

/** Компенсація за спором (претензія → акт врегулювання). Суми бачать лише сторони договору з правом «суми». */
export type Compensation = {
  id: number;
  number: string;
  kind: "shortage" | "damage" | "idle";
  kind_display: string;
  state: "claim" | "settlement" | "signed" | "cancelled";
  state_display: string;
  dispute_id: number;
  payer: "carrier" | "customer";
  payer_display: string;
  claimed_amount: number | null;
  amount: number | null;
  limit_amount: number | null;
  method: "withhold" | "insurance" | "separate";
  method_display: string;
  withheld_amount: number;
  separate_amount: number;
  freight_amount: number | null;
  invoiced_idle: number | null;
  settlement_due_at: string | null;
  customer_signed_at: string | null;
  carrier_signed_at: string | null;
  accepted_by_silence: boolean;
  docs: ("claim" | "act")[];
  actions: { sign_customer: boolean; sign_carrier: boolean; method: boolean };
};
export type TripCompensations = {
  items: Compensation[];
  can_claim: { id: number; reason_display: string; claim_amount: number | null }[];
  insured: boolean;
};
/** Компенсації рейсу у «Фінансах» — лише показ (реального утримання з резерву немає до банку). */
export type CompensationFinance = {
  withheld: number; pending: number; payout: number; refund: number; separate: number;
  idle_correction: number; final: boolean; count: number;
};

/** Умови простою замовлення — окремо для завантаження й вивантаження. Безкоштовний час, год;
 * ставка понад норму, грн/год (0 — не оплачується; null — не видно: відправник, одержувач). */
export type IdleTerms = {
  loading_free_hours: number;
  loading_idle_rate: number | null;
  unloading_free_hours: number;
  unloading_idle_rate: number | null;
  /** Компенсація холостої подачі при скасуванні рейсу замовником менш ніж за 12 год, % фрахту */
  idle_run_percent?: number | null;
};

export type Allocation = {
  id: number;
  carrier: CompanyBrief;
  carrier_rating: CarrierRatingFull;
  trips: number;
  volume_t: number;
  rate: number | null;
  amount: number | null;
  contract_number: string;
  contract_status: string;
  contract_status_display: string;
  signed_at: string | null;
  /** власний транспорт замовника: без договору-заявки, рахунків і плати платформи */
  own_fleet?: boolean;
  /** скільки рейсів уже заплановано (крім скасованих) */
  used_trips?: number;
  // --- узгодження договору-заявки (хвиля 5) ---
  /** є непогоджена пропозиція змін: договір не підписують */
  negotiating?: boolean;
  /** період завантаження за договором (погоджений або із замовлення) */
  date_from?: string;
  date_to?: string;
};

export type Offer = {
  id: number;
  carrier: CompanyBrief;
  carrier_rating: CarrierRatingFull;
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
  /** ПІБ — усім; телефон — перевізнику й замовнику; посвідчення — лише перевізнику. */
  driver: { name: string; phone?: string; license?: string } | null;
  planned_t: number;
  loaded_t: number | null;
  unloaded_t: number | null;
  arrived_loading_at: string | null;
  departed_loading_at: string | null;
  arrived_unloading_at: string | null;
  delivered_at: string | null;
  position: { lat: number; lng: number; at: string } | null;
  /** null, поки стоїть позначка «Інцидент»: час прибуття призупинено. */
  eta: string | null;
  /** Позначка «спір»: скільки відкритих спорів (рейс іде далі своїми кроками). */
  disputes_open: number;
  /** Позначка «Інцидент» (ДТП, поломка) — з якого часу й що сталося. */
  incident: { since: string; note: string } | null;
  /** Запити на зміну рейсу, що чекають відповіді */
  pending_changes?: number;
  /** власний транспорт замовника: без договору, рахунків і плати платформи */
  own_fleet?: boolean;
  /** Хвиля 5: внутрішній код платформи (SHL-XXXX-XXXX) — для пошуку й майбутнього QR у ТТН. */
  platform_code?: string;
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
  /** Подія під час повітряної тривоги (ПС-17). */
  air_alert: boolean;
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
  /** Години вікна завантаження (хвиля 4); у зафіксованих раніше ТТН немає. */
  loading_hours?: string;
  unloading_point: string;
  cargo: {
    name: string;
    unit: string;
    quantity: string;
    price_per_t: string;
    sum: string;
    packaging: string;
    accompanying_docs: string;
    /** Ставка ПДВ вантажу, % (для ціни без ПДВ у формі № 1-ТН); у зафіксованих раніше ТТН немає. */
    vat_percent?: string;
    /** Хвиля 5: ставка ПДВ ("20", "14", "7", "0" або "none" — без ПДВ); у зафіксованих раніше ТТН немає. */
    vat_rate?: string;
    temperature?: string;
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
  /** Під час стоянки була повітряна тривога: простій рахується, але з позначкою (ПС-17). */
  air_alert: boolean;
  /** Лише завантаження: від коли простій — з вини відправника («Затримка відвантаження»). */
  shipper_fault_since?: string | null;
};

/** Простої рейсу. Ставки й суми — null для тих, хто не бачить ціни фрахту. final — обидва простої відомі. */
export type Idle = {
  loading: IdlePoint;
  unloading: IdlePoint;
  over_hours: number;
  amount: number | null;
  final: boolean;
  air_alert: boolean;
};

/** Спір за рейсом (ОП-3, рішення 29.12.2026) — позначка рейсу, а не статус.
 *  Суми (claim_amount, decision_amount) — null для тих, хто їх не бачить. actions — що може поточний користувач. */
export type DisputeState = "open" | "escalated" | "review" | "decided" | "settled" | "resolved" | "rejected" | "objected";
export type Dispute = {
  id: number;
  reason: "shortage" | "damage" | "idle" | "late" | "mismatch" | "documents" | "other";
  reason_display: string;
  description: string;
  state: DisputeState;
  state_display: string;
  is_active: boolean;
  opened_role: Role;
  opened_role_display: string;
  opened_company: CompanyBrief;
  created_at: string;
  claim_amount: number | null;
  claim_computed: boolean;
  response_due_at: string | null;
  respondent_role: Role;
  respondent_company: CompanyBrief;
  response: "" | "agree" | "disagree";
  response_display: string;
  response_text: string;
  responded_company: string | null;
  responded_at: string | null;
  escalated_at: string | null;
  escalation_reason: string;
  escalation_reason_display: string;
  resolution: string;
  decision_amount: number | null;
  decision_rejects: boolean;
  decided_at: string | null;
  acceptance_due_at: string | null;
  customer_accepted_at: string | null;
  carrier_accepted_at: string | null;
  objection_text: string;
  objected_company: string | null;
  objected_at: string | null;
  resolved_at: string | null;
  attachments: { id: number; name: string; company: string; created_at: string; url: string }[];
  actions: { respond: boolean; escalate: boolean; accept: boolean; object: boolean };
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
  /** distance_km — дорогами (сервіс маршрутів) або оцінка замовника; road_path — лінія доріг для карти. */
  route: { from: PointBrief; to: PointBrief; distance_km: number | null; road_path: [number, number][] };
  my_roles: Role[];
  damage_note: string;
  signed_shipper_at: string | null;
  signed_driver_at: string | null;
  signed_consignee_at: string | null;
  disputes: Dispute[];
  can_open_dispute: boolean;
  /** Причини, з яких ще можна відкрити спір (з тієї самої двох відкритих не буває). */
  dispute_reasons: { value: string; label: string }[];
  /** Хвиля 4: до коли можна відкрити спір про недостачу (hours після приймання); null — приймання ще не було. */
  shortage_dispute?: { until: string; hours: number; expired: boolean } | null;
  /** Заморожено за відкритими спорами, грн (лише тим, хто бачить ціну фрахту). */
  disputed_amount: number | null;
  can_clear_incident: boolean;
  insurance: Insurance;
  idle: Idle;
  site_reports: SiteReport[];
};

export type SiteReportKind = "mismatch" | "loading_delay" | "refusal";

/** Повідомлення складу (хвиля Д-1). author — null, якщо автора не видно (перевізнику в скарзі на машину). */
export type SiteReport = {
  id: number;
  kind: SiteReportKind;
  kind_display: string;
  reason: string;
  reason_display: string;
  note: string;
  ready_at: string | null;
  where: string;
  author: { company: CompanyBrief; role_display: string } | null;
  has_photo: boolean;
  created_at: string;
  reviewed_at: string | null;
};

/** Прогноз для складу одержувача: скільки машин заплановано до нього на день, без номерів. */
export type TripForecast = { date: string; point: { id: number; name: string }; trips: number; planned_t: number | null };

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

/** Рахунки рейсу, які бачить користувач. available=false — рейс ще не доставлено.
 *  freight_bill — рахунок і акт на фрахт, куди увійшла ТТН (null — ще не в рахунку);
 *  freight_blocked — перевізнику: чому ТТН ще не можна включити ("" — можна; null — не перевізник або вже в рахунку). */
export type TripInvoices = {
  available: boolean;
  kinds: InvoiceKind[];
  invoices: InvoiceBrief[];
  freight_bill?: FreightBillLink | null;
  freight_blocked?: string | null;
};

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
  /** переадресація: доплата — простій і доплата за зміну маршруту (для приміток під рахунком) */
  idle_total?: number | string;
  redirect_total?: number | string;
  vat: number;
  vat_payer: boolean;
  total_in_words: string;
  vat_in_words: string;
  created_at: string;
  /** коригування рахунків (хвиля 6): коригування до цього рахунку */
  corrections?: InvoiceCorrectionBrief[];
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
  /** Хвиля 4: оцінки за критеріями (null — не оцінено; у старих відгуках усі null) */
  criteria?: CarrierCriteria;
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
  rating: CarrierRatingFull;
  criteria?: CarrierCriterionLabel[];
};

export type CarrierReviews = {
  carrier: { id: number; title: string };
  rating: CarrierRatingFull;
  criteria?: CarrierCriterionLabel[];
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
  archived_at: string | null; // автопарк і водій: архівовано оператором після продажу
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
  /** Центр одиниці з OpenStreetMap (null — координат немає). */
  lat: number | null;
  lng: number | null;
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
  /** Два потоки черги: «Приймання» (unloading) і «Відвантаження» (loading). */
  flows: Record<QueueSide, PointFlow>;
  ramps: number;
  has_scales: boolean;
  scales_max_t: number | null;
  contact_name: string;
  contact_phone: string;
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
  rating: CarrierRatingFull | null;
};

export type CounterpartyDetail = Counterparty & {
  legal_address: string;
  email: string;
  platform_roles: string[];
  /** Відгуки перевізників про цього замовника видно мені (я — акредитований перевізник) */
  customer_reviews_visible?: boolean;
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

/** Запит на зміну рейсу (server/trips/models.py → TripChangeRequest; api/change_views.py). */
export type ChangeRow = { field: string; label: string; old: string; new: string };

export type TripChange = {
  id: number;
  kind: "crew" | "cancel" | "redirect" | "relocate";
  kind_display: string;
  state: "pending" | "approved" | "rejected" | "withdrawn" | "expired";
  state_display: string;
  requested_side: string;
  requested_side_display: string;
  requested_company: string;
  requested_by: string;
  approver_side: string;
  approver_side_display: string;
  reason: string;
  changes: ChangeRow[];
  summary: string;
  trip_status_display: string;
  after_loading: boolean;
  lat: number | null;
  lng: number | null;
  deadline: string | null;
  created_at: string;
  decided_at: string | null;
  decided_by: string;
  decision_note: string;
  applied_at: string | null;
  compensation_percent: number | null;
  compensation_amount: number | null;
  can_approve: boolean;
  can_withdraw: boolean;
} & Partial<RouteChangeFields>;

// --- переадресація й переїзд (задача 2.6) ---
export type RoutePoint = { id: number; name: string; address: string; lat: number | string; lng: number | string };
export type RouteChangeFields = {
  stage: "loading" | "unloading";
  stage_display: string;
  new_point: RoutePoint | null;
  old_point: RoutePoint | null;
  new_consignee: string;
  point_note: string;
  extra_km: number | null;
  has_surcharge: boolean;
  surcharge_unit: "per_t" | "per_trip" | "";
  surcharge_unit_display: string;
  /** null — посада не бачить сум (диспетчер) */
  surcharge_rate: number | string | null;
  surcharge_amount: number | string | null;
  proposed_rate: number | string | null;
  countered_at: string | null;
  countered_by: string;
  idle_hours: number | string | null;
  idle_amount: number | string | null;
  addendum: {
    number: string; customer_signed_at: string | null; carrier_signed_at: string | null; signed: boolean;
    visible: boolean; can_sign: boolean;
  } | null;
  driver_seen_at: string | null;
  can_counter: boolean;
};
export type RouteState = {
  loading_allowed: boolean;
  loading_point: RoutePoint;
  unloading_point: RoutePoint;
  consignee: { id: number; title: string };
  answer_minutes: number;
  rate_unit: "per_t" | "per_trip";
  tonnes: number | string;
};

export type CrewOption = {
  id: number;
  plate: string;
  make_model: string;
  current: boolean;
  trailer: { id: number; plate: string; body: string; body_display: string; body_matches: boolean; current: boolean } | null;
  driver: { id: number; name: string; license_ok: boolean; current: boolean } | null;
};

export type TripChanges = {
  items: TripChange[];
  can_request_crew: boolean;
  can_request_cancel: boolean;
  crew_options: CrewOption[];
  crew_after_loading: boolean;
  order_body_display: string;
  cancel_preview: {
    percent: number | null;
    due: boolean;
    amount: number | null;
    loading_start: string;
    notice_hours: number;
  } | null;
  /** переадресація */
  can_request_route?: boolean;
  route?: RouteState | null;
  /** переадресація: доплата — пропозиції складу змінити маршрут */
  route_proposals?: RouteProposal[];
  can_propose_route?: boolean;
  propose?: ProposeState | null;
};

// --- переадресація: доплата — пропозиція складу змінити маршрут (api/change_views.py) ---
export type RouteMode = "redirect" | "relocate_unloading" | "relocate_loading";
export type RouteProposal = {
  id: number;
  kind: "redirect" | "relocate";
  kind_display: string;
  stage: "loading" | "unloading";
  mode: RouteMode;
  company: string;
  side_display: string;
  proposed_by: string;
  point: RoutePoint;
  consignee: { id: number; title: string } | null;
  reason: string;
  created_at: string;
  state: "open" | "used" | "dismissed";
  state_display: string;
  answered_at: string | null;
  answer_note: string;
  can_use: boolean;
};
export type ProposeState = {
  modes: RouteMode[];
  side: "shipper" | "consignee";
  loading_point: RoutePoint;
  unloading_point: RoutePoint;
  consignee: { id: number; title: string };
};

// --- Документи ТЗ: результат перевірки, позначки, скарги (server/api/fleet_doc_views.py) ---------------

export type FleetDocStatus = { status: "checked" | "not_checked" | "remarks" | "blocked"; label: string };
export type FleetSubjectKind = "tractor" | "trailer" | "driver";

export type FleetComplaint = {
  id: number;
  subject: FleetSubjectKind;
  subject_label: string;
  reason: string;
  reason_display: string;
  note: string;
  has_photo: boolean;
  state: "open" | "answered" | "confirmed" | "rejected" | "blocked";
  state_display: string;
  is_active: boolean;
  created_at: string;
  carrier_reply: string;
  replied_at: string | null;
  decision_note: string;
  decided_at: string | null;
  trip: { id: number; ttn_number: string } | null;
  mine: boolean;
  /** Лише автору скарги; перевізник автора не бачить. */
  author: { company: string; role_display: string } | null;
  can_reply: boolean;
};

export type TripFleetDocs = {
  subjects: { subject: FleetSubjectKind; label: string; status: FleetDocStatus }[];
  can_complain: boolean;
  reasons: { value: string; label: string }[];
  complaints: FleetComplaint[];
};

export type FleetDocReview = FleetDocStatus & {
  flags: { code: string; label: string; level: "warning" | "problem"; text: string }[];
  blocked_reason: string;
  open_complaints: number;
};

export type CarrierFleetDocs = {
  tractors: Record<string, FleetDocReview>;
  trailers: Record<string, FleetDocReview>;
  drivers: Record<string, FleetDocReview>;
  complaints: FleetComplaint[];
  ai_status: string;
};

/* --- Карта замовлень (як на DimRia): мітки, деталі угоди, збережені пошуки ------------------- */

/** Фільтри «Доступних замовлень» — однакові для списку, карти й збереженого пошуку (server/market/filters.py). */
export type MarketFilterParams = {
  q?: string;
  date_from?: string;
  date_to?: string;
  /** Одиниця КАТОТТГ будь-якого рівня: область, громада чи населений пункт завантаження. */
  load_area?: string;
  /** Область вивантаження. */
  unload_area?: string;
  cargo_type?: string;
  body?: string;
  /** Центр і радіус: явний центр (карта, своє місце, точка довідника) або, без lat/lng, — центр load_area. */
  lat?: string;
  lng?: string;
  radius_km?: string;
};

/** Мітка на карті: лише те, що потрібно для мітки (деталі — окремим запитом). */
export type MarketPin = {
  id: number;
  number: number;
  point: number;
  lat: number;
  lng: number;
  /** Сума заявки (бюджет; бачить і диспетчер); null — «запит цін». */
  price: number | null;
  unit: "per_t" | "per_trip";
  cargo: string;
  date_from: string;
  date_to: string;
  free: number;
  /** Є моя пропозиція, що чекає рішення. */
  mine: boolean;
};

/** Центр радіуса, як його зрозумів сервер: явний або центр обраного населеного пункту (from_area). */
export type MarketCenterInfo = { lat: number; lng: number; radius_km: number; from_area: boolean; label: string };

export type MarketMapData = {
  count: number;
  truncated: boolean;
  limit: number;
  items: MarketPin[];
  center: MarketCenterInfo | null;
};

export type MarketPointInfo = { kind_display: string; settlement: string; entrance_note: string; maps_url: string };

export type MarketDetail = Order & {
  free_trips: number;
  my_offers: Offer[];
  notes: string;
  loading_info: MarketPointInfo;
  unloading_info: MarketPointInfo;
  straight_km: number;
  /** Відстань і лінія доріг із сервісу маршрутів; null і [] — сервіс не підключено чи недоступний. */
  road_km: number | null;
  road_path: [number, number][];
  route_url: string;
  customer_info: {
    accreditation: number;
    accreditation_display: string;
    since: string | null;
    orders_completed: number;
    trips_delivered: number;
    /** Рейтинг за відгуками перевізників; null — не видно (перевізник не акредитований). */
    rating: CustomerRating | null;
    reviews_visible: boolean;
  };
};

export type SavedSearch = {
  id: number;
  name: string;
  params: MarketFilterParams;
  labels: Partial<Record<"load_area" | "unload_area" | "cargo_type" | "body", string>>;
  summary: string;
  notify: boolean;
  open_now: number;
  center: MarketCenterInfo | null;
  created_at: string;
};

// --- Черга на точках (хвиля 2; api/queue_views.py) -------------------------------------------------
// два потоки черги: side = бік рейсу; "unloading" — потік «Приймання», "loading" — «Відвантаження»
export type QueueSide = "loading" | "unloading";
export type PointFlow = {
  side: QueueSide; title: string; hint: string; enabled: boolean; schedule: Schedule; own_schedule: boolean;
  hours: string; throughput_per_hour: number | null; queue_mode: "none" | "live" | "slots";
  queue_mode_display: string; queue_required: boolean; late_tolerance_min: number; paused: boolean;
  pause_reason: string;
};
export type QueueState = "booked" | "waiting" | "called" | "serving" | "done" | "no_show" | "cancelled";
export type QueueSlot = { start: string; end: string; free: number; capacity: number };
export type QueueVisit = {
  id: number;
  side: "loading" | "unloading";
  side_display: string;
  point: {
    id: number; name: string; side?: QueueSide; flow?: string; mode: "none" | "live" | "slots"; mode_display: string;
    required: boolean; hours?: string; throughput_per_hour?: number;
  };
  idle_from_call?: boolean;
  state: QueueState;
  state_display: string;
  slot_start: string | null;
  slot_end: string | null;
  slot_confirmed: boolean;
  original_slot_start: string | null;
  arrived_at: string | null;
  late: boolean;
  unbooked: boolean;
  far: boolean;
  distance_m: number | null;
  called_at: string | null;
  call_note: string;
  skipped: number;
  serving_at: string | null;
  done_at: string | null;
  no_show_at: string | null;
  number: number | null;
  ahead: number | null;
  wait_min: number | null;
  paused: boolean;
  pause_reason: string;
  idle_from: string | null;
  on_site_min: number | null;
};
export type TripQueueSide = {
  point: QueueVisit["point"];
  visit: QueueVisit | null;
  can_book: "carrier" | "point" | null;
  slots: QueueSlot[];
  suggestion: { start: string; end: string } | null;
};
export type TripQueue = { sides: Partial<Record<"loading" | "unloading", TripQueueSide>> };
export type QueueFlowInfo = {
  side: QueueSide; title: string; hint: string; mode: "none" | "live" | "slots"; mode_display: string;
  required: boolean; throughput_per_hour: number; hours: string; late_tolerance_min: number;
  paused: boolean; paused_at: string | null; pause_reason: string;
  coming?: number; in_queue?: number; serving?: number;
};
export type QueuePointInfo = {
  id: number; name: string; address: string; use: string; is_owner: boolean; can_manage: boolean; can_act: boolean;
  /** Потоки, які я бачу на цій точці (два потоки черги): спершу приймання, потім відвантаження. */
  sides: QueueSide[];
  flows: Partial<Record<QueueSide, QueueFlowInfo>>;
  paused: boolean;
  coming?: number; in_queue?: number; serving?: number;
};
export type QueueRow = {
  trip_id: number; ttn_number: string; date: string; status: string; status_display: string; cargo: string;
  tractor: string; trailer: string; driver: string; carrier: string; planned_t: number; loaded_t: number | null;
  incident: boolean; side: "loading" | "unloading"; side_display: string; visit_id: number | null;
  state: QueueState | null; state_display: string; slot_start: string | null; slot_end: string | null;
  slot_confirmed?: boolean | null; eta?: string | null; arrived_at?: string | null; late?: boolean;
  unbooked?: boolean; idle_from_call?: boolean; far?: boolean; distance_m?: number | null; called_at?: string | null; call_note?: string;
  skipped?: number; serving_at?: string | null; done_at?: string | null; number?: number | null;
  ahead?: number | null; wait_min?: number | null; on_site_min?: number | null; can_skip?: boolean;
};
export type QueueScreen = {
  point: QueuePointInfo;
  date: string;
  tabs: { coming: QueueRow[]; queue: QueueRow[]; serving: QueueRow[] };
};

// --- карта: координати й відгуки — відгуки перевізників про замовників (хвиля 2) ---------------------
export type CustomerCriterion = "payment" | "idle" | "weight";
export type CustomerRating = CarrierRating & { criteria: Record<CustomerCriterion, number | null> };

export type CustomerReview = Omit<Review, "customer" | "criteria"> & {
  criteria: Record<CustomerCriterion, number | null>;
  /** Перевізник-автор — лише самому замовнику */
  carrier?: string;
};

export type CriterionLabel = { key: CustomerCriterion; label: string };

export type TripCustomerReviewState = {
  review: CustomerReview | null;
  criteria: CriterionLabel[];
  can_write: boolean;
  can_edit: boolean;
  is_carrier: boolean;
  /** Замовник рейсу може відповісти (ще не відповідав) */
  can_reply: boolean;
  rating: CustomerRating;
  customer: { id: number; title: string };
};

export type CustomerReviews = {
  customer: { id: number; title: string };
  rating: CustomerRating;
  criteria: CriterionLabel[];
  can_reply: boolean;
  reviews: CustomerReview[];
};

// --- інтеграції: облікові системи (хвиля 4, server/integrations/cabinet.py) ---------------------
export type IntegrationKey = {
  id: number;
  name: string;
  scope: "read";
  scope_display: string;
  prefix: string;
  created_at: string;
  created_by: string;
  last_used_at: string | null;
  revoked_at: string | null;
  is_active: boolean;
};

export type IntegrationWebhook = {
  id: number;
  url: string;
  events: string[];
  is_active: boolean;
  secret_hint: string;
  created_at: string;
  created_by: string;
};

export type IntegrationDelivery = {
  id: number;
  event: string;
  event_display: string;
  url: string;
  state: "pending" | "sent" | "failed";
  state_display: string;
  attempts: number;
  created_at: string;
  next_attempt_at: string;
  sent_at: string | null;
  last_status: number | null;
  last_error: string;
};

export type IntegrationsOverview = {
  /** Чи ввімкнено відправку подій на платформі (INTEGRATION_WEBHOOKS_ENABLED) */
  webhooks_enabled: boolean;
  events: { value: string; label: string }[];
  keys: IntegrationKey[];
  webhooks: IntegrationWebhook[];
  deliveries: IntegrationDelivery[];
};

// --- посилання на замовлення для знайомих перевізників (рішення 30.12.2026) -----------------------

/** Особисте посилання зі ставкою в блоці «Поділитися» картки замовлення (саме посилання — лише при створенні). */
export type OrderShareLinkRow = {
  id: number;
  kind: "open" | "personal";
  status: "active" | "accepted" | "revoked" | "expired";
  status_display: string;
  /** null — посада не бачить сум. */
  rate: number | null;
  trips: number | null;
  company_code: string;
  expires_at: string | null;
  created_at: string;
  created_by: string;
  accepted_at: string | null;
  accepted_company: string;
  contract_id: number | null;
  revoked_at: string | null;
};

export type OrderShareState = {
  can_issue: boolean;
  can_issue_personal: boolean;
  free_trips: number;
  rate_unit: "per_t" | "per_trip";
  rate_suffix: string;
  budget_rate: number | null;
  max_days: number;
  default_days: number;
  /** Звичайне посилання — одне на замовлення; його можна скопіювати будь-коли. */
  open: { path: string; created_at: string } | null;
  personal: OrderShareLinkRow[];
  /** Щойно видане посилання (у відповіді на створення). */
  issued_path?: string;
  issued_id?: number;
};

export type SharedPoint = { name: string; kind_display: string; settlement: string };

/** Сторінка за посиланням `/o/<код>`: лише те, що можна показати без входу. */
export type SharedOrder = {
  kind: "open" | "personal";
  closed: string | null;
  order: {
    number: number;
    cargo_name: string;
    cargo_type: string;
    packaging: string;
    total_t: number;
    trip_t: number;
    planned_trips: number;
    free_trips: number;
    body_display: string;
    temperature: string;
    date_from: string;
    date_to: string;
    rate_unit: "per_t" | "per_trip";
    rate_unit_display: string;
    budget_rate: number | null;
    loading: SharedPoint;
    unloading: SharedPoint;
    distance_km: number | null;
    straight_km: number;
    loading_free_hours: number;
    loading_idle_rate: number;
    unloading_free_hours: number;
    unloading_idle_rate: number;
    idle_run_percent: number | null;
    customer: string;
    customer_accreditation: string;
  };
  offer: { rate: number; trips: number; volume_t: number; company_code: string; expires_at: string } | null;
  /** null — гість без входу. */
  viewer: {
    logged_in: true;
    has_company: boolean;
    order_id: number | null;
    own_order: boolean;
    is_carrier: boolean;
    in_market: boolean;
    can_offer: boolean;
    can_accept: boolean;
    reason: string | null;
    allocation_id: number | null;
    accepted_by_me: boolean;
    my_offer: { status: string; status_display: string; trips: number } | null;
  } | null;
};

// --- Хвиля 4: критерії у відгуку замовника про перевізника (вчасність, стан вантажу, документи) ---
export type CarrierCriterion = "punctuality" | "cargo_condition" | "documents";
export type CarrierCriteria = Record<CarrierCriterion, number | null>;
export type CarrierCriterionLabel = { key: CarrierCriterion; label: string };
/** Рейтинг перевізника із середніми за критеріями (null — критерій ще ніхто не оцінив). */
export type CarrierRatingFull = CarrierRating & { criteria?: CarrierCriteria };

// --- Хвиля 5: дашборди за період (сервер — api/analytics.py) ---------------------------------------
export type AnalyticsRole = "customer" | "carrier" | "shipper" | "consignee";
/** Числа з сервера: null — немає даних (напр. ще ніхто не прибув). Гроші є лише в тих, хто бачить суми. */
type N = number | null;
export type AnalyticsDay = { date: string; trips: number; delivered: number; tonnes: number; freight?: number };
export type CustomerAnalytics = {
  role: "customer";
  date_from: string;
  date_to: string;
  money: boolean;
  summary: {
    trips: number; delivered: number; tonnes: number; own_fleet_trips: number;
    shortage_t: number; shortage_over_t: number; shortage_trips: number; idle_hours: number;
    reserved_trips: number; not_reserved_trips: number;
    freight?: number; rate_per_t?: N; shortage_uah?: number; idle_uah?: number; reserved_uah?: number; not_reserved_uah?: number;
  };
  sections: {
    by_day: AnalyticsDay[];
    orders: { order_id: number; number: number; cargo: string; route: string; status: string; plan_t: number; fact_t: number; percent: N; trips_done: number; trips_assigned: number }[];
    routes: { route: string; trips: number; tonnes: number; freight: number; rate_per_t: N }[];
    carriers: { carrier_id: number; carrier: string; trips: number; arrived: number; on_time_pct: N; weighed: number; shortage_t: number; over_trips: number; punctuality_mark: N }[];
    idle: { side: string; hours: number; amount?: number }[];
  };
};
export type CarrierAnalytics = {
  role: "carrier";
  date_from: string;
  date_to: string;
  money: boolean;
  summary: { trips: number; delivered: number; tonnes: number; idle_hours: number; shortage_t: number; shortage_trips: number; revenue?: number; rate_per_t?: N };
  sections: {
    by_day: AnalyticsDay[];
    trucks: { tractor_id: number; plate: string; trips: number; busy_days: number; idle_days: number; percent: N }[];
    points: { point: string; side: string; visits: number; avg_hours: number; max_hours: number; over_hours: number }[];
    drivers: { driver_id: number; driver: string; search: string; weighed: number; shortage_t: number; over_trips: number; avg_t: N }[];
    docs: { what: string; doc: string; date: string; days_left: number }[];
  };
};
export type SiteAnalytics = {
  role: "shipper" | "consignee";
  date_from: string;
  date_to: string;
  money: false;
  summary: { cars: number; tonnes: number; avg_stay_hours: N; called: number; skipped: number; no_show: number; weighed: number; discrepancies: number };
  sections: {
    by_day: { date: string; cars: number; tonnes: number; avg_stay_hours: N }[];
    heatmap: { weekday: number; hour: number; cars: number }[];
    carriers: { carrier_id: number; carrier: string; trips: number; with_diff: number; diff_t: number; percent: N }[];
  };
};

// --- ТТН: серія номерів відправника й реєстр ТТН (хвиля 5) ---

/** Серія ТТН вантажовідправника: «<префікс>-<рік>-<6 цифр>». prefix порожній — підбирається з назви (suggested_prefix). */
export type TtnSeries = {
  company: number;
  is_shipper: boolean;
  prefix: string;
  suggested_prefix: string;
  start_number: number;
  year: number;
  last_issued: number;
  next_number: string;
  can_edit: boolean;
};

/** Рядок реєстру ТТН (GET /api/ttn/). Лише ТТН, де моя компанія — замовник, перевізник, відправник чи одержувач. */
export type TtnRow = {
  id: number;
  ttn_number: string;
  platform_code: string;
  date: string;
  status: string;
  status_display: string;
  order: { id: number; number: number };
  /** № замовлення / № рейсу в ньому, напр. «1042/03». */
  order_ref: string;
  customer: CompanyBrief;
  carrier: CompanyBrief;
  shipper: CompanyBrief;
  consignee: CompanyBrief;
  tractor: string;
  trailer: string;
  driver: string;
  cargo: string;
  cargo_type: string;
  loaded_t: number | null;
  unloaded_t: number | null;
  shortage_t: number | null;
  /** Підписи е-ТТН (імітація Вчасно): коли підписали відправник, водій, одержувач. */
  signatures: { shipper: string | null; driver: string | null; consignee: string | null };
  sign_state: "unsigned" | "partial" | "signed";
  sign_state_display: string;
  my_roles: Role[];
  /** Лише замовнику й перевізнику з правом «суми»: рахунок і акт на фрахт, куди увійшла ТТН (null — ще не в рахунку). */
  freight_bill?: FreightBillLink | null;
  /** Доставлена ТТН без рахунку — перевізник може включити її в рахунок і акт. */
  billable?: boolean;
};

// --- Коригування рахунків (хвиля 6): коригування до рахунку на фрахт чи на послуги платформи ---------------

export type InvoiceCorrectionBrief = {
  id: number;
  number: string;
  date: string;
  kind: InvoiceKind;
  /** Старий рахунок за рейсом; null — коригування до рахунку й акта на фрахт (freight_bill_id). */
  invoice_id: number | null;
  invoice_number: string;
  invoice_date: string;
  freight_bill_id: number | null;
  trip_id: number;
  ttn_number: string;
  reason: "weight" | "idle" | "redirect" | "other";
  reason_display: string;
  basis: string;
  before_total: number;
  after_total: number;
  /** Плюс — замовник доплачує, мінус — повертається замовнику. */
  difference: number;
  vat: number;
  vat_payer: boolean;
};

/** Різниця за коригуваннями рейсу: commission — лише замовнику (перевізнику null). */
export type CorrectionFinance = {
  freight: number;
  commission: number | null;
  total: number;
  refund: number;
  topup: number;
  count: number;
  numbers: string[];
};

export type TripCorrections = { items: InvoiceCorrectionBrief[]; finance: CorrectionFinance | null };

type CorrectionCells = { quantity: number; price: number; total: number };

export type InvoiceCorrectionDoc = InvoiceCorrectionBrief & {
  kind_display: string;
  /** № акта, якщо коригування до рахунку й акта на фрахт. */
  act_number: string;
  issuer: InvoiceParty;
  issuer_is_platform: boolean;
  payer: InvoiceParty;
  trip: { id: number; ttn_number: string; order_id: number; order_number: number };
  contract_number: string;
  invoice_total: number;
  rows: { description: string; unit: string; before: CorrectionCells | null; after: CorrectionCells | null; difference: number }[];
  dispute_id: number | null;
  compensation: { id: number; number: string } | null;
  difference_in_words: string;
  vat_in_words: string;
  created_at: string;
};

// --- місячний акт платформи й акт звірки (server: billing/statements.py, billing/reconciliation.py) ---

export type PlatformActState = "issued" | "signed" | "accepted" | "objected";

/** Акт наданих послуг платформи за місяць (GET /api/platform-acts/). Суми — лише посадам із правом «суми». */
export type PlatformActBrief = {
  id: number;
  number: string;
  date: string;
  /** Перше число місяця. */
  period: string;
  period_title: string;
  customer: string;
  total: number;
  vat: number;
  vat_payer: boolean;
  tonnes: number;
  trips_count: number;
  /** Сплачено через резерви рейсів. */
  reserved_total: number;
  /** До сплати за рахунком за місяць (рейси без резерву). */
  due_total: number;
  /** Порожньо — усе сплачено резервами, рахунку за місяць немає. */
  invoice_number: string;
  invoice_paid_at: string | null;
  state: PlatformActState;
  state_display: string;
  signed_at: string | null;
  accepted_at: string | null;
  /** Коли акт стане прийнятим мовчанням (null — уже підписано, заперечено або мовчання вимкнено). */
  accept_deadline: string | null;
  objection: string;
};

export type PlatformActLine = {
  trip_id: number;
  ttn_number: string;
  trip_date: string;
  delivered_on: string;
  route: string;
  tonnes: number;
  /** null — старий резерв із відсотком від фрахту. */
  fee_per_t: number | null;
  tariff: string;
  total: number;
  paid_by_reserve: boolean;
  /** Рейс попереднього місяця, рахунок за яким з'явився після його закриття. */
  earlier_period: boolean;
  invoice_id: number;
};

/** Друкована форма акта й рахунку за місяць (GET /api/platform-acts/<id>/). */
export type PlatformActDoc = PlatformActBrief & {
  period_to: string;
  period_text: string;
  issuer: InvoiceParty;
  payer: InvoiceParty;
  lines: PlatformActLine[];
  due_lines: PlatformActLine[];
  total_in_words: string;
  vat_in_words: string;
  due_vat: number;
  due_in_words: string;
  due_vat_in_words: string;
  free_tonnes: number;
  signed_by: string;
  objected_at: string | null;
  can_sign: boolean;
};

export type PlatformActList = { accept_days: number; can_sign: boolean; results: PlatformActBrief[] };

export type ReconciliationRow = {
  date: string;
  document: string;
  debit: number;
  credit: number;
  kind: string;
  trip_id: number | null;
};

/** Акт звірки за період (GET /api/reconciliation/?counterparty=<id>|platform&date_from&date_to).
 *  Сальдо з боку моєї компанії: «+» — нам винні, «−» — ми винні. mirror — те саме з боку контрагента. */
export type Reconciliation = {
  company: { name: string; code: string; address: string };
  counterparty: { name: string; code: string; address: string };
  with_platform: boolean;
  date_from: string;
  date_to: string;
  opening: number;
  debit: number;
  credit: number;
  closing: number;
  rows: ReconciliationRow[];
  mirror: { opening: number; debit: number; credit: number; closing: number };
  /** Довідково: гроші в резерві, ще не виплачені (сальдо не змінюють). */
  reserved: { date: string; ttn_number: string; trip_id: number; amount: number; frozen: number }[];
  closing_text: string;
};

// --- рахунок і акт на фрахт з вибраних ТТН (server: billing/freight_bills.py) ---

export type FreightBillState = "issued" | "signed" | "objected" | "cancelled";

/** У якому рахунку й акті на фрахт ТТН («Фінанси», картка рейсу, реєстр ТТН). */
export type FreightBillLink = {
  id: number;
  invoice_number: string;
  act_number: string;
  date: string;
  state: FreightBillState;
  state_display: string;
};

export type FreightBillBrief = {
  id: number;
  invoice_number: string;
  act_number: string;
  date: string;
  carrier: { id: number; name: string };
  customer: { id: number; name: string };
  period_from: string;
  period_to: string;
  trips_count: number;
  tonnes: number;
  freight_total: number;
  idle_total: number;
  redirect_total: number;
  adjust_total: number;
  total: number;
  vat: number;
  vat_payer: boolean;
  state: FreightBillState;
  state_display: string;
  signed_at: string | null;
  objection: string;
  objected_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string;
  /** Моя сторона документа. */
  side: "carrier" | "customer";
};

export type FreightBillList = { can_create: boolean; can_sign: boolean; results: FreightBillBrief[] };

type IdleCell = { hours: number; price: number; total: number };
type ExtraLine = { description: string; quantity: number | string; unit: string; price: number | string; total: number | string };

export type FreightBillLine = {
  position: number;
  trip_id: number;
  ttn_number: string;
  trip_date: string;
  delivered_on: string;
  order_number: number;
  contract_number: string;
  route: string;
  cargo: string;
  description: string;
  quantity: number;
  unit: string;
  price: number;
  weight_t: number | null;
  freight: number;
  idle_loading: IdleCell;
  idle_unloading: IdleCell;
  idle_total: number;
  redirect_lines: ExtraLine[];
  redirect_total: number;
  adjust_lines: ExtraLine[];
  adjust_total: number;
  total: number;
};

export type FreightBillDoc = FreightBillBrief & {
  issuer: InvoiceParty;
  payer: InvoiceParty;
  lines: FreightBillLine[];
  total_in_words: string;
  vat_in_words: string;
  signed_by: string;
  created_at: string;
  corrections: InvoiceCorrectionBrief[];
  can_sign: boolean;
  can_cancel: boolean;
};

/** ТТН, яку перевізник може включити в рахунок і акт (GET /api/freight-bills/new/). blocked — чому ні. */
export type FreightBillCandidate = {
  id: number;
  ttn_number: string;
  date: string;
  delivered_on: string | null;
  order: { id: number; number: number };
  customer: { id: number; name: string };
  route: string;
  cargo: string;
  weight_t: number | null;
  rate: number;
  rate_suffix: string;
  freight: number;
  idle: number;
  redirect: number;
  total: number;
  blocked: string;
  warnings: string[];
};

export type FreightBillCandidates = { results: FreightBillCandidate[]; customers: { id: number; name: string }[] };
