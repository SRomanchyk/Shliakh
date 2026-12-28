/** Варіанти вибору у формах. Мають збігатися з choices у моделях сервера
 * (server/fleet/models.py, server/points/models.py, server/companies/models.py). */

export type Choice = { value: string; label: string };

export const OWNERSHIP: Choice[] = [
  { value: "own", label: "Власність" },
  { value: "leasing", label: "Лізинг" },
  { value: "rent", label: "Оренда" },
];

export const TRAILER_KIND: Choice[] = [
  { value: "semi", label: "Напівпричіп" },
  { value: "trailer", label: "Причіп" },
];

export const BODY: Choice[] = [
  { value: "grain", label: "Зерновоз" },
  { value: "tent", label: "Тент" },
  { value: "reefer", label: "Рефрижератор" },
  { value: "tank", label: "Цистерна" },
  { value: "flatbed", label: "Бортовий" },
];

export const POINT_KIND: Choice[] = [
  { value: "elevator", label: "Елеватор" },
  { value: "warehouse", label: "Склад" },
  { value: "terminal", label: "Термінал" },
  { value: "threshing", label: "Тік" },
  { value: "mill", label: "Млин / переробка" },
  { value: "port", label: "Порт" },
  { value: "other", label: "Інше" },
];

export const POINT_USE: Choice[] = [
  { value: "loading", label: "Завантаження" },
  { value: "unloading", label: "Вивантаження" },
  { value: "both", label: "Завантаження й вивантаження" },
];

export const LEGAL_FORM: Choice[] = ["ТОВ", "ФОП", "ПП", "ПСП", "ФГ", "СТОВ", "АТ", "ПрАТ", "Інше"].map((v) => ({ value: v, label: v }));
