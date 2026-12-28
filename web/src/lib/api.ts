"use client";

import { useCallback, useEffect, useState } from "react";

/** Помилка від сервера з людським поясненням. */
export class ApiError extends Error {
  constructor(public status: number, message: string, public data?: unknown) {
    super(message);
  }
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

async function ensureCsrf() {
  if (!csrfToken()) await fetch("/api/auth/csrf", { credentials: "same-origin" });
}

function messageFrom(status: number, data: unknown): string {
  if (data && typeof data === "object") {
    const d = data as Record<string, unknown>;
    if (typeof d.detail === "string") return d.detail;
    const first = Object.values(d)[0];
    if (Array.isArray(first) && typeof first[0] === "string") return first[0];
  }
  if (status === 403) return "Немає доступу. Увійдіть ще раз.";
  if (status === 404) return "Не знайдено.";
  return `Помилка сервера (${status}). Спробуйте ще раз.`;
}

/** Запит до API Django. Шлях без /api і без скісної риски в кінці: "orders/12". */
export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const isForm = init.body instanceof FormData; // файли: браузер сам поставить multipart-заголовок
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    await ensureCsrf();
    headers["X-CSRFToken"] = csrfToken();
    if (!isForm) headers["Content-Type"] = "application/json";
  }
  const res = await fetch(`/api/${path.replace(/^\/|\/$/g, "")}`, {
    method,
    headers,
    credentials: "same-origin",
    body: init.body === undefined ? undefined : isForm ? (init.body as FormData) : JSON.stringify(init.body),
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, messageFrom(res.status, data), data);
  return data as T;
}

/** Завантажити дані для екрана: { data, error, loading, reload }. */
export function useApi<T>(path: string | null) {
  const [tick, setTick] = useState(0);
  const key = path ? `${path}#${tick}` : null;
  // Що й для якого запиту вже отримано; «завантаження» — коли отримане не для поточного запиту.
  const [state, setState] = useState<{ key: string | null; data: T | null; error: ApiError | null }>({
    key: null,
    data: null,
    error: null,
  });

  useEffect(() => {
    if (!path || !key) return;
    let alive = true;
    api<T>(path)
      .then((data) => alive && setState({ key, data, error: null }))
      .catch((e) => {
        const error = e instanceof ApiError ? e : new ApiError(0, "Немає зв’язку із сервером.");
        if (alive) setState((s) => ({ key, data: s.data, error }));
      });
    return () => {
      alive = false;
    };
  }, [path, key]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data: state.data, error: state.error, loading: key !== null && state.key !== key, reload };
}

/** Скільки рядків просимо за раз; сервер віддає не більше 200. */
export const PAGE_SIZE = 50;

/** Сторінка списку з сервера (?limit=&offset=). Додаткові поля (лічильники вкладок, підсумки) — у X. */
export type Page<T, X extends object = object> = { count: number; limit: number; offset: number; results: T[] } & X;

/** Значення, що оновлюється із затримкою: пошук іде на сервер, коли людина перестала друкувати. */
export function useDebounced<T>(value: T, ms = 300): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** Як дістати рядки й загальну кількість з відповіді (для відповідей, що не мають вигляду Page). */
export type PickRows<R, T> = (data: R) => { rows: T[]; count: number };
const pickPage = <T,>(data: Page<T>) => ({ rows: data.results, count: data.count });

/** Список сторінками з кнопкою «Показати ще».
 *  path — адреса з фільтрами, без limit/offset; щойно path змінюється, список починається спочатку.
 *  pick — функція, оголошена поза компонентом (інакше запит повторюватиметься).
 *  data — остання відповідь сервера: з неї беруть лічильники вкладок, підсумки тощо. */
export function usePagedList<T, R = Page<T>>(path: string | null, pick?: PickRows<R, T>, size = PAGE_SIZE) {
  const select = (pick ?? pickPage) as PickRows<R, T>;
  const [tick, setTick] = useState(0);
  const key = path ? `${path}#${tick}` : null;
  const [want, setWant] = useState<{ key: string | null; offset: number }>({ key: null, offset: 0 });
  const offset = want.key === key ? want.offset : 0;
  const [state, setState] = useState<{
    key: string | null;
    offset: number;
    rows: T[];
    count: number;
    data: R | null;
    error: ApiError | null;
  }>({ key: null, offset: 0, rows: [], count: 0, data: null, error: null });

  useEffect(() => {
    if (!path || !key) return;
    let alive = true;
    const sep = path.includes("?") ? "&" : "?";
    api<R>(`${path}${sep}limit=${size}&offset=${offset}`)
      .then((data) => {
        if (!alive) return;
        const { rows, count } = select(data);
        setState((s) => ({
          key,
          offset,
          rows: offset > 0 && s.key === key ? [...s.rows.slice(0, offset), ...rows] : rows,
          count,
          data,
          error: null,
        }));
      })
      .catch((e) => {
        const error = e instanceof ApiError ? e : new ApiError(0, "Немає зв’язку із сервером.");
        if (alive) setState((s) => ({ ...s, error }));
      });
    return () => {
      alive = false;
    };
  }, [path, key, offset, size, select]);

  const ready = state.key === key && state.offset === offset;
  const more = useCallback(() => setWant({ key, offset: state.rows.length }), [key, state.rows.length]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return {
    /** Уже завантажені рядки (під час нового запиту — попередні, щоб екран не блимав). */
    rows: state.rows,
    count: state.count,
    data: state.data,
    error: state.error,
    loading: key !== null && !ready,
    hasMore: ready && state.rows.length < state.count,
    more,
    reload,
  };
}

/** Адреса з параметрами запиту; порожні значення пропускаються. */
export function withParams(path: string, params: Record<string, string | number | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}
