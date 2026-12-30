"use client";

import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";

/** Значення форми: рядки, прапорці або порожньо. Файли — окремо. */
export type FormValues = Record<string, string | boolean | number | null>;

/** Стан форми, що надсилається на сервер: значення, помилки біля полів, «зберігається». */
export function useForm<V extends FormValues>(initial: V) {
  const [values, setValues] = useState<V>(initial);
  const [files, setFiles] = useState<Record<string, File | null>>({});
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const set = <K extends keyof V>(k: K, v: V[K]) => setValues((s) => ({ ...s, [k]: v }));
  const setFile = (k: string, f: File | null) => setFiles((s) => ({ ...s, [k]: f }));
  const err = (k: string) => errors[k]?.[0];

  /** Надіслати форму (файли — як multipart). Повертає відповідь сервера або null при помилці.
   * override — надіслати інші значення замість полів форми (напр. лише is_active). */
  async function submit<T>(path: string, override?: FormValues, withFiles = override === undefined): Promise<T | null> {
    setBusy(true);
    setProblem(null);
    setErrors({});
    const body = new FormData();
    for (const [k, v] of Object.entries(override ?? values)) {
      body.append(k, typeof v === "boolean" ? (v ? "1" : "0") : v == null ? "" : String(v));
    }
    if (withFiles) for (const [k, f] of Object.entries(files)) if (f) body.append(k, f);
    try {
      return await api<T>(path, { method: "POST", body });
    } catch (e) {
      if (e instanceof ApiError) {
        const d = e.data as { errors?: Record<string, string[]> } | undefined;
        if (d?.errors) setErrors(d.errors);
        // Помилка без поля (напр. перетин періодів) показується вгорі форми
        setProblem(d?.errors?.__all__?.[0] ?? e.message);
      } else setProblem("Немає зв’язку із сервером.");
      return null;
    } finally {
      setBusy(false);
    }
  }

  return { values, set, setFile, files, err, problem, busy, submit };
}

/** Рядок форми: підпис ліворуч, поле, підказка або помилка під полем. */
export function Row({ label, error, hint, children }: { label: string; error?: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="grid grid-cols-1 items-start gap-1 py-1 sm:grid-cols-[170px_minmax(0,1fr)] sm:gap-3">
      <span className="label sm:pt-1.5">{label}</span>
      <span className="flex min-w-0 flex-col gap-0.5">
        {children}
        {hint && !error && <span className="text-[11px] text-quiet">{hint}</span>}
        {error && <span className="text-[12px] text-red-700">{error}</span>}
      </span>
    </label>
  );
}

/** Скан-копія: що вже завантажено і вибір нового файлу. */
export function ScanInput({
  has,
  href,
  onChange,
}: {
  has: boolean;
  href?: string;
  onChange: (f: File | null) => void;
}) {
  return (
    <span className="flex flex-col gap-0.5">
      {has && href ? (
        <a href={href} target="_blank" rel="noreferrer" className="text-[12px]">переглянути завантажений скан</a>
      ) : (
        <span className="text-[12px] text-quiet">{has ? "скан є" : "скану ще немає"}</span>
      )}
      <input type="file" accept=".pdf,.jpg,.jpeg,.png" className="block w-full text-[12px]"
        onChange={(e) => onChange(e.target.files?.[0] ?? null)} />
      <span className="text-[11px] text-quiet">PDF, JPG або PNG, до 10 МБ{has ? "; новий файл замінить старий" : ""}</span>
    </span>
  );
}

/** Вікно поверх списку з формою (як діалог в Odoo). Esc — закрити. На комп'ютері вікно перетягують за заголовок,
 * щоб побачити список під ним; на телефоні воно на весь екран і не рухається. */
export function Dialog({
  title,
  onClose,
  footer,
  children,
  wide,
}: {
  title: string;
  onClose: () => void;
  footer: React.ReactNode;
  children: React.ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Зсув вікна від центру, коли його перетягли за заголовок
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const drag = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);

  function startDrag(e: React.PointerEvent<HTMLDivElement>) {
    if (e.button !== 0 || (e.target as HTMLElement).closest("button") || !window.matchMedia("(min-width: 640px)").matches) return;
    drag.current = { x: e.clientX, y: e.clientY, ox: offset.x, oy: offset.y };
    e.currentTarget.setPointerCapture(e.pointerId);
    e.preventDefault();
  }

  function moveDrag(e: React.PointerEvent<HTMLDivElement>) {
    const d = drag.current;
    if (!d) return;
    // Заголовок не виїжджає за край екрана, щоб вікно завжди можна було повернути
    const x = Math.max(-window.innerWidth / 2 + 80, Math.min(window.innerWidth / 2 - 80, d.ox + e.clientX - d.x));
    const y = Math.max(-24, Math.min(window.innerHeight - 100, d.oy + e.clientY - d.y));
    setOffset({ x, y });
  }

  return (
    <div className="fixed inset-0 z-[2000] flex items-start justify-center overflow-y-auto bg-black/30 sm:p-8" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      {/* На телефоні вікно — на весь екран; кнопки внизу завжди видно */}
      <div role="dialog" aria-modal="true" aria-label={title} className={`flex min-h-full w-full flex-col bg-white shadow-lg sm:block sm:min-h-0 sm:rounded sm:border sm:border-line ${wide ? "max-w-4xl" : "max-w-2xl"}`}
        style={offset.x || offset.y ? { transform: `translate(${offset.x}px, ${offset.y}px)` } : undefined}>
        <div className="sticky top-0 z-10 flex items-center border-b border-line bg-white px-3 py-2 select-none sm:static sm:cursor-move sm:px-4"
          title="Перетягніть, щоб посунути вікно" onPointerDown={startDrag} onPointerMove={moveDrag}
          onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}>
          <h2 className="text-[15px] font-semibold">{title}</h2>
          <button type="button" className="-my-1 ml-auto flex h-9 w-9 items-center justify-center text-[22px] leading-none text-quiet hover:text-neutral-900 sm:h-auto sm:w-auto sm:text-[18px]" onClick={onClose} aria-label="Закрити">×</button>
        </div>
        <div className="flex-1 px-3 py-3 sm:px-4">{children}</div>
        <div className="sticky bottom-0 flex flex-wrap items-center gap-2 border-t border-line bg-white px-3 py-2 sm:static sm:px-4">{footer}</div>
      </div>
    </div>
  );
}

/** Повідомлення про помилку вгорі форми. */
export function Problem({ text }: { text: string | null }) {
  return text ? <p role="alert" className="mb-2 rounded border border-red-200 bg-red-50 px-3 py-2 text-red-800">{text}</p> : null;
}
