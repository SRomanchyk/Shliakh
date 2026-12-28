"use client";

/**
 * Робота водія при поганому зв'язку.
 *
 * Кожна дія водія (кроки рейсу, вага, затримка, проблема, фото, GPS) спершу кладеться в чергу на телефоні
 * (IndexedDB — сховище браузера, що переживає перезавантаження сторінки й телефона), а потім надсилається
 * по черзі. Немає мережі — дія лишається в черзі й піде сама, коли зв'язок з'явиться.
 *
 * Кожна дія має свій ідентифікатор (client_id) і час натискання (at). Сервер за ідентифікатором
 * розпізнає повтор і не створює дубліката, а час у журналі рейсу — саме час натискання.
 */

import { useCallback, useEffect, useRef, useState } from "react";

export type QueuedAction = {
  id: string; // client_id
  token: string;
  tripId: number;
  step: string;
  body: Record<string, string | number | null>;
  photo?: Blob;
  photoName?: string;
  at: string; // коли водій натиснув
  label: string; // що показати водієві: «Я на місці», «Фото»…
  seq: number; // порядок
};

export type Rejected = { id: string; label: string; message: string; at: string };

const DB_NAME = "shliakh-driver";
const STORE = "queue";
const RETRY_EVERY_MS = 20_000;
const MAX_GPS_QUEUED = 300; // ~10 годин без зв'язку при точці раз на 2 хв

// --- Сховище ----------------------------------------------------------------------------------

const memory = new Map<string, QueuedAction>(); // запасний варіант, якщо IndexedDB недоступна

function openDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(STORE)) req.result.createObjectStore(STORE, { keyPath: "id" });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => resolve(null);
    req.onblocked = () => resolve(null);
  });
}

let dbPromise: Promise<IDBDatabase | null> | null = null;
const db = () => (dbPromise ??= openDb());

function tx<T>(mode: IDBTransactionMode, run: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return db().then(
    (d) =>
      new Promise<T>((resolve, reject) => {
        if (!d) return reject(new Error("no-idb"));
        const req = run(d.transaction(STORE, mode).objectStore(STORE));
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      }),
  );
}

async function putAction(a: QueuedAction) {
  try {
    await tx("readwrite", (s) => s.put(a));
  } catch {
    memory.set(a.id, a);
  }
}

async function deleteAction(id: string) {
  memory.delete(id);
  try {
    await tx("readwrite", (s) => s.delete(id));
  } catch {
    /* лише пам'ять */
  }
}

export async function listQueue(token: string): Promise<QueuedAction[]> {
  let stored: QueuedAction[] = [];
  try {
    stored = await tx<QueuedAction[]>("readonly", (s) => s.getAll());
  } catch {
    /* немає IndexedDB */
  }
  return [...stored, ...memory.values()].filter((a) => a.token === token).sort((a, b) => a.seq - b.seq);
}

export function newClientId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

let lastSeq = 0;
function nextSeq() {
  lastSeq = Math.max(Date.now() * 1000, lastSeq + 1);
  return lastSeq;
}

// --- Надсилання -------------------------------------------------------------------------------

type SendResult = { kind: "ok" } | { kind: "retry" } | { kind: "rejected"; message: string };

async function send(a: QueuedAction): Promise<SendResult> {
  const url = `/api/driver/${a.token}/trips/${a.tripId}/${a.step}`;
  let res: Response;
  try {
    if (a.photo) {
      const form = new FormData();
      for (const [k, v] of Object.entries(a.body)) if (v != null) form.append(k, String(v));
      form.append("client_id", a.id);
      form.append("at", a.at);
      form.append("photo", a.photo, a.photoName || "photo.jpg");
      res = await fetch(url, { method: "POST", body: form });
    } else {
      res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ ...a.body, client_id: a.id, at: a.at }),
      });
    }
  } catch {
    return { kind: "retry" }; // немає мережі
  }
  if (res.ok) return { kind: "ok" };
  if (res.status >= 500 || res.status === 429 || res.status === 408) return { kind: "retry" };
  const data = await res.json().catch(() => ({}));
  const message =
    typeof data?.detail === "string"
      ? data.detail
      : res.status === 404
        ? "Рейс більше не призначено вам або посилання відкликано."
        : `Помилка ${res.status}`;
  return { kind: "rejected", message };
}

let flushing: Promise<FlushResult> | null = null;
export type FlushResult = { sent: string[]; rejected: Rejected[]; left: number };

/** Надіслати чергу по черзі. Якщо мережі немає — зупинитися й спробувати пізніше. */
export function flushQueue(token: string): Promise<FlushResult> {
  if (flushing) return flushing;
  flushing = (async () => {
    const sent: string[] = [];
    const rejected: Rejected[] = [];
    const queue = await listQueue(token);
    let left = queue.length;
    for (const a of queue) {
      const r = await send(a);
      if (r.kind === "retry") break;
      await deleteAction(a.id);
      left -= 1;
      if (r.kind === "ok") sent.push(a.id);
      else if (a.step !== "position") rejected.push({ id: a.id, label: a.label, message: r.message, at: a.at });
    }
    return { sent, rejected, left };
  })().finally(() => {
    flushing = null;
  });
  return flushing;
}

// --- Відхилені дії: щоб водій їх побачив і після перезавантаження ------------------------------

const rejectedKey = (token: string) => `shliakh-driver-rejected:${token}`;

function loadRejected(token: string): Rejected[] {
  try {
    return JSON.parse(localStorage.getItem(rejectedKey(token)) || "[]");
  } catch {
    return [];
  }
}

function saveRejected(token: string, list: Rejected[]) {
  try {
    localStorage.setItem(rejectedKey(token), JSON.stringify(list.slice(-20)));
  } catch {
    /* сховище повне — не критично */
  }
}

// --- Хук для сторінки водія -------------------------------------------------------------------

export type EnqueueResult = { state: "sent" } | { state: "queued" } | { state: "rejected"; message: string };

export function useDriverQueue(token: string, onSent: () => void) {
  const [pending, setPending] = useState<QueuedAction[]>([]);
  const [rejected, setRejected] = useState<Rejected[]>([]);
  const [online, setOnline] = useState(true);
  const onSentRef = useRef(onSent);
  useEffect(() => {
    onSentRef.current = onSent;
  }, [onSent]);

  const refresh = useCallback(async () => setPending(await listQueue(token)), [token]);

  const flush = useCallback(async (): Promise<FlushResult> => {
    const r = await flushQueue(token);
    if (r.rejected.length) {
      setRejected((prev) => {
        const next = [...prev, ...r.rejected];
        saveRejected(token, next);
        return next;
      });
    }
    await refresh();
    if (r.sent.length || r.rejected.length) onSentRef.current();
    return r;
  }, [token, refresh]);

  useEffect(() => {
    // Стан мережі й збережене — лише в браузері, після першого показу сторінки
    /* eslint-disable react-hooks/set-state-in-effect */
    setRejected(loadRejected(token));
    setOnline(navigator.onLine);
    /* eslint-enable react-hooks/set-state-in-effect */
    flush();
    const goOnline = () => {
      setOnline(true);
      flush();
    };
    const goOffline = () => setOnline(false);
    window.addEventListener("online", goOnline);
    window.addEventListener("offline", goOffline);
    const timer = window.setInterval(() => {
      listQueue(token).then((q) => {
        if (q.length) flush();
      });
    }, RETRY_EVERY_MS);
    return () => {
      window.removeEventListener("online", goOnline);
      window.removeEventListener("offline", goOffline);
      window.clearInterval(timer);
    };
  }, [token, flush]);

  /** Покласти дію в чергу й одразу спробувати надіслати. */
  const enqueue = useCallback(
    async (a: Omit<QueuedAction, "id" | "token" | "seq" | "at"> & { at?: string }): Promise<EnqueueResult> => {
      const action: QueuedAction = { ...a, id: newClientId(), token, seq: nextSeq(), at: a.at ?? new Date().toISOString() };
      if (action.step === "position") {
        const gps = (await listQueue(token)).filter((q) => q.step === "position");
        for (const old of gps.slice(0, Math.max(0, gps.length - MAX_GPS_QUEUED + 1))) await deleteAction(old.id);
      }
      await putAction(action);
      await refresh();
      let r = await flush();
      const handled = (x: FlushResult) => x.sent.includes(action.id) || x.rejected.some((j) => j.id === action.id);
      // Якщо саме йшло надсилання попередніх дій, нова могла в нього не потрапити — ще одна спроба
      if (!handled(r) && navigator.onLine && (await listQueue(token)).some((q) => q.id === action.id)) {
        r = await flush();
      }
      if (r.sent.includes(action.id)) return { state: "sent" };
      const rej = r.rejected.find((x) => x.id === action.id);
      if (rej) {
        // Водій бачить причину одразу — у списку «не прийнято» її не дублюємо
        setRejected((prev) => {
          const next = prev.filter((x) => x.id !== action.id);
          saveRejected(token, next);
          return next;
        });
        return { state: "rejected", message: rej.message };
      }
      return { state: "queued" };
    },
    [token, refresh, flush],
  );

  const dismissRejected = useCallback(() => {
    setRejected([]);
    saveRejected(token, []);
  }, [token]);

  return { pending, rejected, online, enqueue, flush, dismissRejected };
}

// --- Останні дані сторінки: щоб відкрити її й без мережі ---------------------------------------

const homeKey = (token: string) => `shliakh-driver-home:${token}`;

export function saveHome(token: string, data: unknown) {
  try {
    localStorage.setItem(homeKey(token), JSON.stringify({ savedAt: new Date().toISOString(), data }));
  } catch {
    /* не критично */
  }
}

export function loadHome<T>(token: string): { savedAt: string; data: T } | null {
  try {
    const raw = localStorage.getItem(homeKey(token));
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function forgetHome(token: string) {
  try {
    localStorage.removeItem(homeKey(token));
  } catch {
    /* не критично */
  }
}
