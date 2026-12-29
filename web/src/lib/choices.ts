/** Варіанти вибору у формах. Мають збігатися з choices у моделях сервера
 * (server/fleet/models.py, server/points/models.py, server/companies/models.py).
 *
 * Типи кузова й категорії посвідчень — довідники, які веде оператор в адмінці (ОП-4):
 * їх не записано тут, а беремо з сервера через useCatalog(). */

import { useApi } from "./api";

export type Choice = { value: string; label: string };

/** Довідники оператора з /api/catalog: лише активні значення, у порядку довідника. */
export type CatalogChoices = { bodies: Choice[]; license_categories: Choice[] };

export function useCatalog(): CatalogChoices | null {
  return useApi<CatalogChoices>("catalog").data;
}

/** Варіанти довідника + поточне значення запису, якщо його вже вимкнено (щоб не зникло з форми). */
export function withCurrent(options: Choice[], value: string | undefined, label: string | undefined): Choice[] {
  if (!value || options.some((o) => o.value === value)) return options;
  return [...options, { value, label: `${label || value} (вимкнено)` }];
}

export const OWNERSHIP: Choice[] = [
  { value: "own", label: "Власність" },
  { value: "leasing", label: "Лізинг" },
  { value: "rent", label: "Оренда" },
];

export const TRAILER_KIND: Choice[] = [
  { value: "semi", label: "Напівпричіп" },
  { value: "trailer", label: "Причіп" },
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

export const QUEUE_MODE: Choice[] = [
  { value: "none", label: "Без черги" },
  { value: "live", label: "Жива черга" },
  { value: "slots", label: "Запис на час (слоти)" },
];

export const TITLE_DOC: Choice[] = [
  { value: "ownership", label: "Право власності" },
  { value: "lease", label: "Договір оренди" },
  { value: "other", label: "Інший документ" },
];

export const LEGAL_FORM: Choice[] = ["ТОВ", "ФОП", "ПП", "ПСП", "ФГ", "СТОВ", "АТ", "ПрАТ", "Інше"].map((v) => ({ value: v, label: v }));
