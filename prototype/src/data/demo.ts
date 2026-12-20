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
};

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
