"use client";

import { useState } from "react";
import { api, ApiError } from "./api";

/** Дія-кнопка: запит POST, стан «виконується» і помилка людською мовою. */
export function useAction(onDone?: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(path: string, body: unknown = {}): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await api(path, { method: "POST", body });
      onDone?.();
      return true;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
      return false;
    } finally {
      setBusy(false);
    }
  }

  return { run, busy, error, clearError: () => setError(null) };
}
