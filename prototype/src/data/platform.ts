// Нова модель даних платформи (див. «Уточнені вимоги» в CLAUDE.md).
// Усі компанії, адреси, номери й люди вигадані. Коди ЄДРПОУ частково приховані.
//
// Як пов’язано:
//   Компанія (одна або кілька ролей) ── Точка (місце завантаження/вивантаження)
//   Замовлення (обсяг, напр. 300 т) ── ділиться між перевізниками ── Рейси
//   Рейс = одна ТТН: тягач + причіп + водій перевізника
//   Автопарк: тягачі, причепи, водії; прив’язки «водій ↔ тягач» і «причіп ↔ тягач» з періодами

// ───────────────────────── Учасники ─────────────────────────

export type Role = "customer" | "shipper" | "consignee" | "carrier";

export const roleLabel: Record<Role, string> = {
  customer: "Замовник",
  shipper: "Вантажовідправник",
  consignee: "Вантажоодержувач",
  carrier: "Перевізник",
};

export type Company = {
  id: string;
  name: string;
  /** ЄДРПОУ (частково приховано) або позначка для ФОП */
  code: string;
  address: string;
  roles: Role[];
  contact: string;
  /** Лише для перевізників: рівень акредитації */
  level?: 1 | 2 | 3;
};

export const companies: Company[] = [
  { id: "agroshid", name: "ТОВ «Агро-Схід»", code: "ЄДРПОУ 42••••15", address: "м. Київ, вул. Січових Стрільців, 21", roles: ["customer"], contact: "Сергій Р., менеджер з логістики" },
  { id: "nyva", name: "ПСП «Нива Полтавщини»", code: "ЄДРПОУ 03••••48", address: "Полтавська обл., с. Мачухи, вул. Шевченка, 2", roles: ["shipper"], contact: "Ігор Т., агроном" },
  { id: "pelevator", name: "ТОВ «Полтавський елеватор»", code: "ЄДРПОУ 00••••62", address: "м. Полтава, вул. Заводська, 12", roles: ["shipper"], contact: "Олена В., диспетчер" },
  { id: "kremelevator", name: "ТОВ «Кременчуцький КХП»", code: "ЄДРПОУ 00••••91", address: "м. Кременчук, вул. Портова, 5", roles: ["shipper"], contact: "Андрій Л., начальник зміни" },
  { id: "terminal", name: "ТОВ «Чорноморський зерновий термінал»", code: "ЄДРПОУ 38••••04", address: "Одеська обл., м. Чорноморськ, вул. Транспортна, 1", roles: ["consignee"], contact: "Диспетчерська терміналу" },
  { id: "kyivmlyn", name: "ПрАТ «Київмлин»", code: "ЄДРПОУ 00••••17", address: "м. Київ, вул. Електродна, 4", roles: ["consignee"], contact: "Приймальна лабораторія" },
  { id: "izmailport", name: "ТОВ «Дунай-Агротермінал»", code: "ЄДРПОУ 41••••36", address: "Одеська обл., м. Ізмаїл, вул. Портова, 7", roles: ["consignee"], contact: "Чергова зміна" },
  { id: "pivdentrans", name: "ТОВ «Південьтранс-Агро»", code: "ЄДРПОУ 41••••27", address: "м. Одеса, вул. Промислова, 33", roles: ["carrier"], contact: "Диспетчер Віктор", level: 3 },
  { id: "zernolog", name: "ТОВ «Зерно-Логістик»", code: "ЄДРПОУ 39••••54", address: "м. Дніпро, просп. Слобожанський, 90", roles: ["carrier"], contact: "Диспетчер Ірина", level: 2 },
  { id: "kovalenko", name: "ФОП Коваленко О. В.", code: "ФОП, РНОКПП приховано", address: "м. Миргород, вул. Гоголя, 15", roles: ["carrier"], contact: "Олександр Коваленко", level: 2 },
  { id: "dniprokargo", name: "ТОВ «Дніпро-Карго»", code: "ЄДРПОУ 44••••81", address: "м. Дніпро, вул. Казакова, 3", roles: ["carrier"], contact: "Диспетчер Максим", level: 2 },
];

export const company = (id: string) => companies.find((c) => c.id === id)!;

// ───────────────────────── Точки завантаження / вивантаження ─────────────────────────

export type PointType = "Елеватор" | "Тік" | "Склад" | "Термінал" | "Млин";

export type Point = {
  id: string;
  name: string;
  companyId: string;
  type: PointType;
  use: "loading" | "unloading" | "both";
  address: string;
  lat: number;
  lng: number;
  hours: string;
  ramps: number;
  scales: boolean;
  contact: string;
};

export const points: Point[] = [
  { id: "nyva-tik", name: "Тік ПСП «Нива Полтавщини»", companyId: "nyva", type: "Тік", use: "loading", address: "Полтавська обл., с. Мачухи, тік №2", lat: 49.6431, lng: 34.3712, hours: "06:00–21:00, у сезон цілодобово", ramps: 2, scales: true, contact: "Ігор Т." },
  { id: "pelevator", name: "Полтавський елеватор", companyId: "pelevator", type: "Елеватор", use: "both", address: "м. Полтава, вул. Заводська, 12", lat: 49.6101, lng: 34.5862, hours: "Цілодобово", ramps: 4, scales: true, contact: "Олена В." },
  { id: "kremelevator", name: "Кременчуцький КХП", companyId: "kremelevator", type: "Елеватор", use: "both", address: "м. Кременчук, вул. Портова, 5", lat: 49.0587, lng: 33.4310, hours: "07:00–22:00", ramps: 3, scales: true, contact: "Андрій Л." },
  { id: "terminal", name: "Зерновий термінал, порт Чорноморськ", companyId: "terminal", type: "Термінал", use: "unloading", address: "м. Чорноморськ, вул. Транспортна, 1, в’їзд №3", lat: 46.2936, lng: 30.6614, hours: "Цілодобово, запис у чергу обов’язковий", ramps: 8, scales: true, contact: "Диспетчерська" },
  { id: "kyivmlyn", name: "Київмлин, приймання зерна", companyId: "kyivmlyn", type: "Млин", use: "unloading", address: "м. Київ, вул. Електродна, 4", lat: 50.4012, lng: 30.6345, hours: "08:00–20:00", ramps: 2, scales: true, contact: "Лабораторія" },
  { id: "izmailport", name: "Дунай-Агротермінал", companyId: "izmailport", type: "Термінал", use: "unloading", address: "м. Ізмаїл, вул. Портова, 7", lat: 45.3402, lng: 28.8471, hours: "Цілодобово", ramps: 4, scales: true, contact: "Чергова зміна" },
];

export const point = (id: string) => points.find((p) => p.id === id)!;

// ───────────────────────── Автопарк перевізника ─────────────────────────

export type BodyType = "Зерновоз" | "Тент" | "Рефрижератор" | "Цистерна";

export type Ownership = {
  kind: "Власність" | "Лізинг" | "Оренда";
  /** Документ, що підтверджує право власності чи користування */
  doc: string;
};

/** Тягач. Тип кузова в нього немає: його визначає причіп */
export type Tractor = {
  id: string;
  carrierId: string;
  model: string;
  plate: string;
  vin: string;
  year: number;
  /** Свідоцтво про реєстрацію ТЗ (техпаспорт) */
  regCert: string;
  ownership: Ownership;
};

export type Trailer = {
  id: string;
  carrierId: string;
  model: string;
  plate: string;
  body: BodyType;
  capacityT: number;
  regCert: string;
  ownership: Ownership;
};

export type Driver = {
  id: string;
  carrierId: string;
  name: string;
  /** Посвідчення водія: серія й номер, категорії, термін */
  license: { number: string; categories: string; validTo: string };
};

/** Прив’язка з періодом: «з» і «по» у форматі РРРР-ММ-ДД; to = null — досі діє */
export type Period = { from: string; to: string | null };
export type DriverAssignment = Period & { tractorId: string; driverId: string };
export type TrailerCoupling = Period & { tractorId: string; trailerId: string };

const own = (cert: string): Ownership => ({ kind: "Власність", doc: `Свідоцтво про реєстрацію ТЗ ${cert}, власник — перевізник` });

export const tractors: Tractor[] = [
  { id: "t-pt-1", carrierId: "pivdentrans", model: "MAN TGX 18.480", plate: "BH 2731 EK", vin: "WMA06XZZ7KM••••21", year: 2021, regCert: "САА 512734", ownership: own("САА 512734") },
  { id: "t-pt-2", carrierId: "pivdentrans", model: "MAN TGX 18.440", plate: "BH 6604 EM", vin: "WMA06XZZ1JM••••08", year: 2019, regCert: "САА 498120", ownership: own("САА 498120") },
  { id: "t-pt-3", carrierId: "pivdentrans", model: "DAF XF 480", plate: "BH 1187 EP", vin: "XLRTEH4300G••••55", year: 2022, regCert: "САВ 102388", ownership: { kind: "Лізинг", doc: "Договір фінансового лізингу № 14/22-Л до 30.09.2027" } },
  { id: "t-zl-1", carrierId: "zernolog", model: "Scania R450", plate: "AE 7120 KT", vin: "YS2R4X20005••••47", year: 2020, regCert: "СХЕ 334091", ownership: own("СХЕ 334091") },
  { id: "t-zl-2", carrierId: "zernolog", model: "Scania R450", plate: "AE 7121 KT", vin: "YS2R4X20005••••52", year: 2020, regCert: "СХЕ 334092", ownership: { kind: "Оренда", doc: "Договір оренди ТЗ № 7 з ФОП Ткач В. І. до 31.12.2027" } },
  { id: "t-kv-1", carrierId: "kovalenko", model: "DAF XF 460", plate: "BI 3318 HA", vin: "XLRTEH4300G••••12", year: 2018, regCert: "СХМ 771520", ownership: own("СХМ 771520") },
  { id: "t-dk-1", carrierId: "dniprokargo", model: "Renault T 480", plate: "AE 5561 OP", vin: "VF611GVA000••••39", year: 2021, regCert: "СХЕ 459903", ownership: own("СХЕ 459903") },
];

export const trailers: Trailer[] = [
  { id: "tr-pt-g1", carrierId: "pivdentrans", model: "Wielton NW-3 зерновоз", plate: "BH 4417 XO", body: "Зерновоз", capacityT: 26, regCert: "САА 512900", ownership: own("САА 512900") },
  { id: "tr-pt-g2", carrierId: "pivdentrans", model: "Schmitz S.KI зерновоз", plate: "BH 4420 XO", body: "Зерновоз", capacityT: 25, regCert: "САА 498333", ownership: own("САА 498333") },
  { id: "tr-pt-g3", carrierId: "pivdentrans", model: "Kögel зерновоз", plate: "BH 5532 XO", body: "Зерновоз", capacityT: 25, regCert: "САВ 102501", ownership: own("САВ 102501") },
  { id: "tr-pt-t1", carrierId: "pivdentrans", model: "Krone Profi Liner тент", plate: "BH 3390 XM", body: "Тент", capacityT: 22, regCert: "САА 440187", ownership: own("САА 440187") },
  { id: "tr-zl-g1", carrierId: "zernolog", model: "Wielton NW-3 зерновоз", plate: "AE 2201 XT", body: "Зерновоз", capacityT: 26, regCert: "СХЕ 334200", ownership: own("СХЕ 334200") },
  { id: "tr-zl-g2", carrierId: "zernolog", model: "Wielton NW-3 зерновоз", plate: "AE 2202 XT", body: "Зерновоз", capacityT: 26, regCert: "СХЕ 334201", ownership: own("СХЕ 334201") },
  { id: "tr-kv-g1", carrierId: "kovalenko", model: "Schmitz S.KI зерновоз", plate: "BI 0712 XB", body: "Зерновоз", capacityT: 25, regCert: "СХМ 771610", ownership: own("СХМ 771610") },
  { id: "tr-kv-t1", carrierId: "kovalenko", model: "Schmitz S.CS тент", plate: "BI 0790 XB", body: "Тент", capacityT: 22, regCert: "СХМ 771611", ownership: own("СХМ 771611") },
  { id: "tr-dk-g1", carrierId: "dniprokargo", model: "Wielton NW-3 зерновоз", plate: "AE 9017 XK", body: "Зерновоз", capacityT: 25, regCert: "СХЕ 460010", ownership: own("СХЕ 460010") },
];

export const drivers: Driver[] = [
  { id: "d-pt-1", carrierId: "pivdentrans", name: "Олег Мартинюк", license: { number: "ВХК 418230", categories: "B, C, CE", validTo: "14.03.2031" } },
  { id: "d-pt-2", carrierId: "pivdentrans", name: "Василь Гнатюк", license: { number: "ВХК 220917", categories: "B, C, CE", validTo: "02.08.2028" } },
  { id: "d-pt-3", carrierId: "pivdentrans", name: "Петро Ковальчук", license: { number: "ОДА 551204", categories: "C, CE", validTo: "19.11.2029" } },
  { id: "d-pt-4", carrierId: "pivdentrans", name: "Руслан Бондар", license: { number: "ОДА 603318", categories: "B, C, CE", validTo: "30.05.2030" } },
  { id: "d-zl-1", carrierId: "zernolog", name: "Дмитро Савчук", license: { number: "ДНА 772015", categories: "C, CE", validTo: "11.01.2029" } },
  { id: "d-zl-2", carrierId: "zernolog", name: "Андрій Мельник", license: { number: "ДНА 640981", categories: "B, C, CE", validTo: "25.09.2030" } },
  { id: "d-kv-1", carrierId: "kovalenko", name: "Олександр Коваленко", license: { number: "ПТА 318842", categories: "B, C, CE", validTo: "07.06.2032" } },
  { id: "d-dk-1", carrierId: "dniprokargo", name: "Сергій Литвин", license: { number: "ДНА 509337", categories: "C, CE", validTo: "16.12.2028" } },
];

export const driverAssignments: DriverAssignment[] = [
  // Південьтранс: водії міняються між тягачами — історія видно в кабінеті перевізника
  { tractorId: "t-pt-1", driverId: "d-pt-2", from: "2026-09-01", to: "2026-11-30" },
  { tractorId: "t-pt-1", driverId: "d-pt-1", from: "2026-12-01", to: null },
  { tractorId: "t-pt-2", driverId: "d-pt-3", from: "2026-07-15", to: null },
  { tractorId: "t-pt-3", driverId: "d-pt-4", from: "2026-10-01", to: "2026-12-10" },
  { tractorId: "t-pt-3", driverId: "d-pt-2", from: "2026-12-11", to: null },
  { tractorId: "t-zl-1", driverId: "d-zl-1", from: "2026-05-01", to: null },
  { tractorId: "t-zl-2", driverId: "d-zl-2", from: "2026-05-01", to: null },
  { tractorId: "t-kv-1", driverId: "d-kv-1", from: "2026-07-01", to: null },
  { tractorId: "t-dk-1", driverId: "d-dk-1", from: "2026-08-01", to: null },
];

export const trailerCouplings: TrailerCoupling[] = [
  // t-pt-1 у листопаді їздив з тентом, з грудня — із зерновозом
  { tractorId: "t-pt-1", trailerId: "tr-pt-t1", from: "2026-11-01", to: "2026-11-30" },
  { tractorId: "t-pt-1", trailerId: "tr-pt-g1", from: "2026-12-01", to: null },
  { tractorId: "t-pt-2", trailerId: "tr-pt-g2", from: "2026-07-15", to: null },
  { tractorId: "t-pt-3", trailerId: "tr-pt-g3", from: "2026-10-01", to: null },
  { tractorId: "t-zl-1", trailerId: "tr-zl-g1", from: "2026-05-01", to: null },
  { tractorId: "t-zl-2", trailerId: "tr-zl-g2", from: "2026-05-01", to: null },
  { tractorId: "t-kv-1", trailerId: "tr-kv-g1", from: "2026-08-01", to: null },
  { tractorId: "t-dk-1", trailerId: "tr-dk-g1", from: "2026-08-01", to: null },
];

/** Хто був водієм / який причіп на тягачі в певний день */
function activeOn<T extends Period>(list: T[], date: string): T | undefined {
  return list.find((a) => a.from <= date && (a.to === null || a.to >= date));
}
export const driverOn = (tractorId: string, date: string) =>
  activeOn(driverAssignments.filter((a) => a.tractorId === tractorId), date)?.driverId;
export const trailerOn = (tractorId: string, date: string) =>
  activeOn(trailerCouplings.filter((a) => a.tractorId === tractorId), date)?.trailerId;

// ───────────────────────── Замовлення і рейси ─────────────────────────

export type OrderStatus = "Чекає пропозицій" | "Підпис договору" | "Виконується" | "Виконано";
export type TripStatus = "Заплановано" | "Завантаження" | "В дорозі" | "Розвантаження" | "Доставлено";

export type Cargo = {
  name: string;
  /** Ціна за тонну з ПДВ — потрібна для ТТН і страхування */
  pricePerT: number;
  packaging: string;
  accompanyingDocs: string;
};

/** Частина замовлення, яку взяв перевізник */
export type Allocation = { carrierId: string; trips: number; ratePerT: number };

export type Order = {
  id: string;
  customerId: string;
  shipperId: string;
  consigneeId: string;
  loadingPointId: string;
  unloadingPointId: string;
  cargo: Cargo;
  totalT: number;
  /** Плановий обсяг одного рейсу */
  tripT: number;
  body: BodyType;
  period: { from: string; to: string };
  status: OrderStatus;
  allocations: Allocation[];
  distanceKm: number;
};

/** Рейс = одна ТТН */
export type Trip = {
  id: string;
  orderId: string;
  /** Номер і дата ТТН */
  ttn: string;
  date: string;
  carrierId: string;
  tractorId: string;
  trailerId: string;
  driverId: string;
  plannedT: number;
  /** Вага за талоном на завантаженні та вивантаженні */
  loadedT?: number;
  unloadedT?: number;
  status: TripStatus;
  /** Час: прибуття на завантаження, виїзд, прибуття на вивантаження (план або факт) */
  times: { loadingArrival?: string; departure?: string; unloadingArrival: string; unloadingNote: "план" | "ETA" | "факт" };
};

export const orders: Order[] = [
  {
    id: "1042",
    customerId: "agroshid",
    shipperId: "nyva",
    consigneeId: "terminal",
    loadingPointId: "nyva-tik",
    unloadingPointId: "terminal",
    cargo: { name: "Кукурудза 3 клас, урожай 2026", pricePerT: 8400, packaging: "Навалом", accompanyingDocs: "Посвідчення про якість, фітосанітарний сертифікат" },
    totalT: 300,
    tripT: 25,
    body: "Зерновоз",
    period: { from: "2026-12-16", to: "2026-12-23" },
    status: "Виконується",
    allocations: [
      { carrierId: "pivdentrans", trips: 8, ratePerT: 1950 },
      { carrierId: "zernolog", trips: 4, ratePerT: 1900 },
    ],
    distanceKm: 480,
  },
  {
    id: "1047",
    customerId: "agroshid",
    shipperId: "pelevator",
    consigneeId: "kyivmlyn",
    loadingPointId: "pelevator",
    unloadingPointId: "kyivmlyn",
    cargo: { name: "Пшениця 2 клас", pricePerT: 9100, packaging: "Навалом", accompanyingDocs: "Посвідчення про якість" },
    totalT: 125,
    tripT: 25,
    body: "Зерновоз",
    period: { from: "2026-12-22", to: "2026-12-26" },
    status: "Підпис договору",
    allocations: [{ carrierId: "kovalenko", trips: 5, ratePerT: 1150 }],
    distanceKm: 345,
  },
  {
    id: "1036",
    customerId: "agroshid",
    shipperId: "kremelevator",
    consigneeId: "izmailport",
    loadingPointId: "kremelevator",
    unloadingPointId: "izmailport",
    cargo: { name: "Соняшник", pricePerT: 19800, packaging: "Навалом", accompanyingDocs: "Посвідчення про якість, фітосанітарний сертифікат" },
    totalT: 75,
    tripT: 25,
    body: "Зерновоз",
    period: { from: "2026-12-09", to: "2026-12-12" },
    status: "Виконано",
    allocations: [{ carrierId: "dniprokargo", trips: 3, ratePerT: 2300 }],
    distanceKm: 560,
  },
  {
    id: "1048",
    customerId: "agroshid",
    shipperId: "pelevator",
    consigneeId: "terminal",
    loadingPointId: "pelevator",
    unloadingPointId: "terminal",
    cargo: { name: "Пшениця 3 клас", pricePerT: 8700, packaging: "Навалом", accompanyingDocs: "Посвідчення про якість" },
    totalT: 500,
    tripT: 25,
    body: "Зерновоз",
    period: { from: "2026-12-27", to: "2027-01-10" },
    status: "Чекає пропозицій",
    allocations: [],
    distanceKm: 470,
  },
];

export const order = (id: string) => orders.find((o) => o.id === id)!;

// Рейси генеруються з замовлень, щоб номери, машини й водії були узгоджені між собою.

const pad = (n: number) => String(n).padStart(2, "0");
const addDays = (iso: string, days: number) => {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};
const ddmm = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;

// «Сьогодні» в демо — 20.12.2026.
// Рейси замовлення 1042 (300 т = 12 × 25 т): Південьтранс — 8 рейсів трьома тягачами, Зерно-Логістик — 4 рейси двома.
// [тягач, дата, статус, прибуття на завантаження, виїзд, прибуття на вивантаження, вага на завантаженні, на вивантаженні]
type Spec = [string, string, TripStatus, string | null, string | null, string, number | null, number | null];
const plan1042: Spec[] = [
  ["t-pt-1", "2026-12-16", "Доставлено", "07:10", "08:05", "16:20", 25.12, 25.08],
  ["t-pt-2", "2026-12-16", "Доставлено", "07:40", "08:30", "16:55", 24.86, 24.84],
  ["t-pt-3", "2026-12-17", "Доставлено", "06:55", "07:50", "15:45", 25.3, 25.24],
  ["t-pt-1", "2026-12-18", "Доставлено", "07:05", "08:00", "16:30", 24.94, 24.91],
  ["t-pt-2", "2026-12-18", "Доставлено", "07:35", "08:25", "17:10", 25.08, 25.03],
  ["t-pt-3", "2026-12-20", "Розвантаження", "06:20", "07:15", "15:40", 25.2, null],
  ["t-pt-1", "2026-12-20", "В дорозі", "07:00", "07:55", "16:40", 24.78, null],
  ["t-pt-2", "2026-12-20", "В дорозі", "07:30", "08:20", "17:25", 25.04, null],
  ["t-zl-1", "2026-12-20", "Завантаження", "12:10", null, "21:30", null, null],
  ["t-zl-2", "2026-12-21", "Заплановано", null, null, "17:00", null, null],
  ["t-zl-1", "2026-12-22", "Заплановано", null, null, "17:00", null, null],
  ["t-zl-2", "2026-12-22", "Заплановано", null, null, "18:00", null, null],
];

function makeTrip(o: Order, n: number, s: Spec): Trip {
  const [tractorId, date, status, la, dep, ua, lt, ut] = s;
  const tractor = tractors.find((t) => t.id === tractorId)!;
  return {
    id: `${o.id}-${pad(n)}`,
    orderId: o.id,
    ttn: `ТТН № ${o.id}/${pad(n)}`,
    date,
    carrierId: tractor.carrierId,
    tractorId,
    trailerId: trailerOn(tractorId, date)!,
    driverId: driverOn(tractorId, date)!,
    plannedT: o.tripT,
    loadedT: lt ?? undefined,
    unloadedT: ut ?? undefined,
    status,
    times: {
      loadingArrival: la ? `${ddmm(date)}, ${la}` : undefined,
      departure: dep ? `${ddmm(date)}, ${dep}` : undefined,
      unloadingArrival: `${ddmm(date)}, ${ua}`,
      unloadingNote: status === "Доставлено" || status === "Розвантаження" ? "факт" : status === "Заплановано" ? "план" : "ETA",
    },
  };
}

function buildTrips(): Trip[] {
  const o1042 = order("1042");
  const o1036 = order("1036");
  return [
    ...plan1042.map((s, i) => makeTrip(o1042, i + 1, s)),
    // Замовлення 1036 виконано: 3 рейси одним тягачем Дніпро-Карго
    ...[0, 1, 2].map((k) =>
      makeTrip(o1036, k + 1, ["t-dk-1", addDays(o1036.period.from, k), "Доставлено", "07:20", "08:15", "17:50", 25 - k * 0.07, 24.97 - k * 0.07])
    ),
  ];
}

export const trips: Trip[] = buildTrips();

export const tripsOf = (orderId: string) => trips.filter((t) => t.orderId === orderId);

/** Прогрес замовлення: скільки тонн доставлено за талонами і скільки рейсів завершено */
export function orderProgress(o: Order) {
  const list = tripsOf(o.id);
  const deliveredT = list.reduce((s, t) => s + (t.unloadedT ?? 0), 0);
  const plannedTrips = Math.ceil(o.totalT / o.tripT);
  return {
    plannedTrips,
    deliveredTrips: list.filter((t) => t.status === "Доставлено").length,
    onRoad: list.filter((t) => t.status === "В дорозі" || t.status === "Завантаження" || t.status === "Розвантаження").length,
    deliveredT: Math.round(deliveredT * 100) / 100,
    pct: Math.min(100, Math.round((deliveredT / o.totalT) * 100)),
  };
}
