// Демо-дані прототипу. Усі назви, номери й суми вигадані.

export type TripStatus =
  | "Очікує пропозицій"
  | "Підпис договору"
  | "Завантаження"
  | "В дорозі"
  | "Доставлено";

export const TRIP_STATUSES: TripStatus[] = [
  "Очікує пропозицій",
  "Підпис договору",
  "Завантаження",
  "В дорозі",
  "Доставлено",
];

export type Trip = {
  id: string;
  from: string;
  to: string;
  distanceKm: number;
  cargo: string;
  weightT: number;
  body: "Зерновоз" | "Тент" | "Рефрижератор" | "Цистерна";
  carrier: string | null;
  status: TripStatus;
  /** Очікуваний або фактичний час прибуття до отримувача */
  arrival: string;
  /** Пояснення до часу прибуття: «план», «ETA», «прибув» */
  arrivalNote: string;
  freightUah: number;
  // ── Дані із застосунку водія (з’являються під час показу) ──
  /** Де водій зараз: їде на завантаження, на завантаженні, в дорозі, на вивантаженні, завершив */
  driverStage?: DriverStage;
  ticketLoading?: boolean;
  ticketUnloading?: boolean;
  /** Звідки починати рух авто на карті: частка маршруту (0 — від початку) */
  simStart?: number;
  delayMin?: number;
  events?: TripEvent[];
};

export type DriverStage = "to-loading" | "at-loading" | "to-unloading" | "at-unloading" | "done";

export type TripEvent = { time: string; text: string; kind: "info" | "warn" };

export const driver = { name: "Олег Мартинюк", plate: "AA 4512 KP" };

export const delayReasons = ["Черга на складі", "Поломка", "ДТП або ремонт дороги", "Блекаут / немає зв’язку", "Інше"];

export const customer = {
  name: "ТОВ «Агро-Схід»",
  accreditation: "Рівень 2 · Акредитований",
  user: "Сергій Р.",
};

export const trips: Trip[] = [
  {
    id: "1048",
    from: "Полтава",
    to: "Чорноморськ",
    distanceKm: 470,
    cargo: "Пшениця, 3 клас",
    weightT: 22,
    body: "Зерновоз",
    carrier: null,
    status: "Очікує пропозицій",
    arrival: "23.12, 15:00–19:00",
    arrivalNote: "план",
    freightUah: 48400,
  },
  {
    id: "1047",
    from: "Миргород",
    to: "Київ",
    distanceKm: 230,
    cargo: "Молочна продукція",
    weightT: 12,
    body: "Рефрижератор",
    carrier: "ФОП Коваленко О. В.",
    status: "Підпис договору",
    arrival: "22.12, 06:00–09:00",
    arrivalNote: "план",
    freightUah: 21600,
  },
  {
    id: "1045",
    from: "Кременчук",
    to: "Одеса",
    distanceKm: 420,
    cargo: "Олія соняшникова",
    weightT: 20,
    body: "Цистерна",
    carrier: "ТОВ «Зерно-Логістик»",
    status: "Завантаження",
    arrival: "21.12, 18:30",
    arrivalNote: "ETA",
    freightUah: 39500,
  },
  {
    id: "1042",
    from: "Полтава",
    to: "Чорноморськ",
    distanceKm: 470,
    cargo: "Пшениця, 3 клас",
    weightT: 22,
    body: "Зерновоз",
    carrier: "ТОВ «Південьтранс-Агро»",
    status: "В дорозі",
    arrival: "20.12, 16:40",
    arrivalNote: "ETA",
    freightUah: 47900,
  },
  {
    id: "1041",
    from: "Лубни",
    to: "Ізмаїл",
    distanceKm: 610,
    cargo: "Кукурудза",
    weightT: 24,
    body: "Зерновоз",
    carrier: "ТОВ «Дніпро-Карго»",
    status: "В дорозі",
    arrival: "21.12, 09:10",
    arrivalNote: "ETA",
    freightUah: 58800,
  },
  {
    id: "1039",
    from: "Полтава",
    to: "Дніпро",
    distanceKm: 150,
    cargo: "Молочна продукція",
    weightT: 10,
    body: "Рефрижератор",
    carrier: "ТОВ «Холод-Транс»",
    status: "Доставлено",
    arrival: "18.12, 14:20",
    arrivalNote: "прибув",
    freightUah: 14500,
  },
  {
    id: "1036",
    from: "Кременчук",
    to: "Чорноморськ",
    distanceKm: 440,
    cargo: "Кукурудза",
    weightT: 24,
    body: "Зерновоз",
    carrier: "ТОВ «Південьтранс-Агро»",
    status: "Доставлено",
    arrival: "16.12, 11:05",
    arrivalNote: "прибув",
    freightUah: 51600,
  },
  {
    id: "1031",
    from: "Гадяч",
    to: "Київ",
    distanceKm: 280,
    cargo: "Пшениця, 2 клас",
    weightT: 22,
    body: "Тент",
    carrier: "ФОП Коваленко О. В.",
    status: "Доставлено",
    arrival: "12.12, 17:45",
    arrivalNote: "прибув",
    freightUah: 30800,
  },
];

export function formatUah(n: number): string {
  return n.toLocaleString("uk-UA") + " грн";
}

// ── Міста для заявки (координати знадобляться для карти на екрані 3) ──

export type City = { name: string; lat: number; lng: number };

export const cities: City[] = [
  { name: "Полтава", lat: 49.5883, lng: 34.5514 },
  { name: "Кременчук", lat: 49.0659, lng: 33.4105 },
  { name: "Миргород", lat: 49.9640, lng: 33.6124 },
  { name: "Лубни", lat: 50.0186, lng: 32.9869 },
  { name: "Гадяч", lat: 50.3712, lng: 34.0008 },
  { name: "Харків", lat: 49.9935, lng: 36.2304 },
  { name: "Дніпро", lat: 48.4647, lng: 35.0462 },
  { name: "Київ", lat: 50.4501, lng: 30.5234 },
  { name: "Вінниця", lat: 49.2331, lng: 28.4682 },
  { name: "Львів", lat: 49.8397, lng: 24.0297 },
  { name: "Миколаїв", lat: 46.9750, lng: 31.9946 },
  { name: "Одеса", lat: 46.4825, lng: 30.7233 },
  { name: "Чорноморськ", lat: 46.3017, lng: 30.6569 },
  { name: "Ізмаїл", lat: 45.3517, lng: 28.8364 },
];

/** Орієнтовна відстань дорогою: пряма відстань × 1,25 */
export function roadDistanceKm(fromName: string, toName: string): number {
  const a = cities.find((c) => c.name === fromName);
  const b = cities.find((c) => c.name === toName);
  if (!a || !b) return 0;
  const rad = (d: number) => (d * Math.PI) / 180;
  const h =
    Math.sin(rad(b.lat - a.lat) / 2) ** 2 +
    Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(rad(b.lng - a.lng) / 2) ** 2;
  return Math.round(2 * 6371 * Math.asin(Math.sqrt(h)) * 1.25);
}

// ── Варіанти для форми заявки ──

export const cargoTypes = [
  "Пшениця, 3 клас",
  "Пшениця, 2 клас",
  "Кукурудза",
  "Соняшник",
  "Олія соняшникова",
  "Молочна продукція",
  "Овочі",
];

export const bodyTypes = ["Зерновоз", "Тент", "Рефрижератор"] as const;

export const loadingWindows = ["06:00–09:00", "07:00–10:00", "10:00–13:00", "13:00–16:00"];

export const temperatureModes = ["+2…+6 °C", "0…+4 °C", "−18 °C"];

// ── Перевізники (знадобляться й для профілю на екрані 5) ──

export type CarrierDoc = {
  name: string;
  detail: string;
  /** Термін дії; null — безстроковий */
  validTo: string | null;
  status: "ok" | "soon";
};

export type Truck = { model: string; plate: string; body: Trip["body"]; capacityT: number };

export type Review = { author: string; date: string; stars: number; text: string };

export type Carrier = {
  slug: string;
  name: string;
  level: 2 | 3;
  levelLabel: string;
  rating: number;
  tripsDone: number;
  onTimePct: number;
  bodies: Trip["body"][];
  truck: string;
  // ── Для профілю перевізника ──
  /** Код ЄДРПОУ для ТОВ; для ФОП номер не показуємо (персональні дані) */
  code: string;
  region: string;
  onPlatformSince: string;
  claims: number;
  ratings: { onTime: number; cargo: number; comms: number };
  fleet: Truck[];
  driversCount: number;
  docs: CarrierDoc[];
  reviews: Review[];
};

/** Документи, які є в кожного акредитованого перевізника; терміни різні */
function baseDocs(license: string, oscpv: string, liability: string, oscpvSoon = false): CarrierDoc[] {
  return [
    { name: "Ліцензія на перевезення вантажів", detail: "Внутрішні перевезення, реєстр Укртрансбезпеки", validTo: license, status: "ok" },
    { name: "Поліс ОСЦПВ на кожне авто", detail: "Перевірено в базі МТСБУ", validTo: oscpv, status: oscpvSoon ? "soon" : "ok" },
    { name: "Страхування відповідальності перевізника", detail: "Покриття до 1 млн грн на рейс", validTo: liability, status: "ok" },
  ];
}

export const carriers: Carrier[] = [
  {
    slug: "pivdentrans-agro",
    name: "ТОВ «Південьтранс-Агро»",
    level: 3,
    levelLabel: "Перевірений партнер",
    rating: 4.9,
    tripsDone: 214,
    onTimePct: 98,
    bodies: ["Зерновоз", "Тент"],
    truck: "MAN TGX",
    code: "ЄДРПОУ 41••••27",
    region: "Одеська обл.",
    onPlatformSince: "березня 2026",
    claims: 0,
    ratings: { onTime: 4.9, cargo: 5.0, comms: 4.8 },
    fleet: [
      { model: "MAN TGX 18.480", plate: "BH 2731 EK", body: "Зерновоз", capacityT: 26 },
      { model: "MAN TGX 18.440", plate: "BH 6604 EM", body: "Зерновоз", capacityT: 25 },
      { model: "DAF XF 480", plate: "BH 1187 EP", body: "Тент", capacityT: 22 },
    ],
    driversCount: 9,
    docs: [
      ...baseDocs("безстрокова", "14.08.2027", "30.06.2027"),
      { name: "Гарантійний депозит на платформі", detail: "Умова рівня 3", validTo: null, status: "ok" },
      { name: "Відеоверифікація керівника", detail: "Пройдено 12.05.2026", validTo: null, status: "ok" },
    ],
    reviews: [
      { author: "ТОВ «Агро-Схід»", date: "16.12.2026", stars: 5, text: "Подали авто вчасно, недостача в межах норми, документи підписали того ж дня." },
      { author: "ПП «Ниви Полтавщини»", date: "02.12.2026", stars: 5, text: "Третій сезон возять нам зерно до порту. Жодної претензії." },
    ],
  },
  {
    slug: "kholod-trans",
    name: "ТОВ «Холод-Транс»",
    level: 3,
    levelLabel: "Перевірений партнер",
    rating: 4.8,
    tripsDone: 91,
    onTimePct: 97,
    bodies: ["Рефрижератор"],
    truck: "Volvo FH, реф.",
    code: "ЄДРПОУ 43••••09",
    region: "Київська обл.",
    onPlatformSince: "квітня 2026",
    claims: 0,
    ratings: { onTime: 4.8, cargo: 4.9, comms: 4.7 },
    fleet: [
      { model: "Volvo FH 460 + Schmitz реф.", plate: "AI 4410 MB", body: "Рефрижератор", capacityT: 20 },
      { model: "Renault T 480 + Krone реф.", plate: "AI 9023 MC", body: "Рефрижератор", capacityT: 20 },
    ],
    driversCount: 5,
    docs: [
      ...baseDocs("безстрокова", "20.10.2027", "31.05.2027"),
      { name: "Санітарні паспорти на авто", detail: "Для харчових продуктів", validTo: "01.09.2027", status: "ok" },
      { name: "Медичні книжки водіїв", detail: "5 з 5 чинні", validTo: "15.03.2027", status: "ok" },
    ],
    reviews: [
      { author: "ТОВ «Агро-Схід»", date: "18.12.2026", stars: 5, text: "Температура трималась +3 °C увесь рейс, графік із реф-установки надіслали разом з актом." },
      { author: "ТОВ «Молочний край»", date: "28.11.2026", stars: 4, text: "Запізнились на 40 хв через чергу на РЦ, але попередили заздалегідь." },
    ],
  },
  {
    slug: "kovalenko",
    name: "ФОП Коваленко О. В.",
    level: 2,
    levelLabel: "Акредитований",
    rating: 4.7,
    tripsDone: 38,
    onTimePct: 96,
    bodies: ["Зерновоз", "Тент", "Рефрижератор"],
    truck: "DAF XF",
    code: "ФОП, РНОКПП приховано",
    region: "Полтавська обл.",
    onPlatformSince: "липня 2026",
    claims: 1,
    ratings: { onTime: 4.6, cargo: 4.8, comms: 4.8 },
    fleet: [
      { model: "DAF XF 460", plate: "BI 3318 HA", body: "Зерновоз", capacityT: 25 },
      { model: "Mercedes Actros + реф.", plate: "BI 5072 HB", body: "Рефрижератор", capacityT: 18 },
    ],
    driversCount: 2,
    docs: [
      ...baseDocs("безстрокова", "01.01.2027", "15.04.2027", true),
      { name: "Санітарний паспорт на реф.", detail: "BI 5072 HB", validTo: "10.06.2027", status: "ok" },
    ],
    reviews: [
      { author: "ТОВ «Агро-Схід»", date: "12.12.2026", stars: 5, text: "Невеликий перевізник, але дуже відповідальний. Завжди на зв’язку." },
      { author: "ТОВ «Лубни-Зерно»", date: "21.10.2026", stars: 4, text: "Одна претензія щодо недостачі 0,4%, врегулювали за фото талонів." },
    ],
  },
  {
    slug: "zerno-logistyk",
    name: "ТОВ «Зерно-Логістик»",
    level: 2,
    levelLabel: "Акредитований",
    rating: 4.6,
    tripsDone: 120,
    onTimePct: 95,
    bodies: ["Зерновоз", "Тент", "Цистерна"],
    truck: "Scania R450",
    code: "ЄДРПОУ 39••••54",
    region: "Дніпропетровська обл.",
    onPlatformSince: "травня 2026",
    claims: 2,
    ratings: { onTime: 4.5, cargo: 4.7, comms: 4.6 },
    fleet: [
      { model: "Scania R450", plate: "AE 7120 KT", body: "Зерновоз", capacityT: 26 },
      { model: "Scania R450", plate: "AE 7121 KT", body: "Зерновоз", capacityT: 26 },
      { model: "Volvo FH + цистерна", plate: "AE 3309 KM", body: "Цистерна", capacityT: 22 },
    ],
    driversCount: 11,
    docs: [
      ...baseDocs("безстрокова", "05.07.2027", "31.03.2027"),
      { name: "Свідоцтво ДОПНВГ для цистерни", detail: "AE 3309 KM", validTo: "20.11.2027", status: "ok" },
    ],
    reviews: [
      { author: "ТОВ «Агро-Схід»", date: "05.12.2026", stars: 5, text: "Привезли кукурудзу до Одеси за графіком." },
      { author: "ФГ «Степове»", date: "14.11.2026", stars: 4, text: "Водій не поставив статус вчасно, але диспетчер одразу відповів." },
    ],
  },
  {
    slug: "dnipro-kargo",
    name: "ТОВ «Дніпро-Карго»",
    level: 2,
    levelLabel: "Акредитований",
    rating: 4.5,
    tripsDone: 57,
    onTimePct: 94,
    bodies: ["Зерновоз", "Тент"],
    truck: "Renault T",
    code: "ЄДРПОУ 44••••81",
    region: "Дніпропетровська обл.",
    onPlatformSince: "серпня 2026",
    claims: 1,
    ratings: { onTime: 4.4, cargo: 4.6, comms: 4.5 },
    fleet: [
      { model: "Renault T 480", plate: "AE 5561 OP", body: "Зерновоз", capacityT: 25 },
      { model: "Iveco S-Way", plate: "AE 8812 OK", body: "Тент", capacityT: 22 },
    ],
    driversCount: 4,
    docs: baseDocs("безстрокова", "11.09.2027", "28.02.2027"),
    reviews: [
      { author: "ТОВ «Агро-Схід»", date: "19.12.2026", stars: 4, text: "Рейс іде за планом, трекінг працює стабільно." },
    ],
  },
];

export function carrierByName(name: string | null): Carrier | undefined {
  return carriers.find((c) => c.name === name);
}

export type Offer = { carrier: Carrier; priceUah: number; pickup: string };

/** Демо-пропозиції: три перевізники з потрібним кузовом, ціни біля бюджету */
export function demoOffers(body: Trip["body"], budgetUah: number, loadingDate: string, window: string): Offer[] {
  const factors = [0.98, 0.93, 1.03];
  const startHour = window.slice(0, 5);
  return carriers
    .filter((c) => c.bodies.includes(body))
    .slice(0, 3)
    .map((carrier, i) => ({
      carrier,
      priceUah: Math.round((budgetUah * factors[i]) / 100) * 100,
      pickup: `${formatDate(loadingDate)} о ${startHour}`,
    }));
}

/** 2026-12-22 → 22.12 */
export function formatDate(iso: string): string {
  const [, m, d] = iso.split("-");
  return `${d}.${m}`;
}
