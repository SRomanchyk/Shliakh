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
