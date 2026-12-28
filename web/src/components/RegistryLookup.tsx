"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";

/** Автозаповнення реквізитів з ЄДР за кодом (П-4 реєстрація, С-1 реквізити компанії).
 *  Сервер відповідає завжди спокійно: якщо реєстр не підключено чи не відповів — лише пояснення,
 *  а людина заповнює поля вручну. Дані з реєстру лише підставляються в поля — їх можна виправити. */

export type RegistryCompany = {
  code: string;
  name: string;
  short_name: string;
  full_name: string;
  legal_form: string;
  legal_form_code: string;
  address: string;
  director: string;
  state: string;
  state_code: "" | "registered" | "terminating" | "terminated";
  state_label: string;
  kved: string;
  kved_name: string;
};

type Answer = {
  connected: boolean;
  status: "found" | "not_found" | "not_connected" | "pending" | "error";
  message: string;
  company: RegistryCompany | null;
};

type Note = { tone: "info" | "ok" | "warn"; text: string };

export const isRegistryCode = (code: string) => /^(\d{8}|\d{10})$/.test(code.replace(/\s/g, ""));

/** Запит до ЄДР і повідомлення під полем. lookup() повертає знайдену компанію або null. */
export function useRegistryLookup() {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note | null>(null);

  async function lookup(code: string): Promise<RegistryCompany | null> {
    const clean = code.replace(/\s/g, "");
    setBusy(true);
    setNote(null);
    try {
      const a = await api<Answer>(`registry/lookup?code=${encodeURIComponent(clean)}`);
      if (a.status === "found" && a.company) {
        const c = a.company;
        const facts = [c.director && `керівник — ${c.director}`, c.kved && `КВЕД ${c.kved}${c.kved_name ? ` ${c.kved_name}` : ""}`]
          .filter(Boolean).join("; ");
        if (c.state_code === "terminated" || c.state_code === "terminating") {
          setNote({ tone: "warn", text: `Увага: у ЄДР компанія має стан «${c.state_label}». Перевірте код. ${facts}` });
        } else {
          setNote({ tone: "ok", text: `Заповнено з ЄДР — перевірте й за потреби виправте.${facts ? ` ${facts}.` : ""}` });
        }
        return c;
      }
      setNote({ tone: a.status === "not_found" ? "warn" : "info", text: a.message });
      return null;
    } catch (e) {
      setNote({ tone: "warn", text: e instanceof ApiError ? e.message : "Немає зв’язку із сервером. Заповніть вручну." });
      return null;
    } finally {
      setBusy(false);
    }
  }

  return { busy, note, lookup };
}

export function RegistryNote({ note }: { note: Note | null }) {
  if (!note) return null;
  const tone = note.tone === "ok" ? "text-teal" : note.tone === "warn" ? "text-amber-800" : "text-quiet";
  return <span role="status" className={`text-[12px] ${tone}`}>{note.text}</span>;
}
