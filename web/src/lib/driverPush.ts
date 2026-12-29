"use client";

/**
 * Push-сповіщення на телефон водія (рішення 29.12.2026). Сервер шифрує й підписує повідомлення сам
 * (server/notifications/webpush.py); тут — service worker /d/sw.js, дозвіл і підписка браузера.
 *
 * Push у браузері працює лише на https (або localhost). iPhone: лише зі сторінки, доданої на головний екран,
 * iOS 16.4 і новіше. Android: Chrome, Edge, Samsung Internet — і з браузера, і з головного екрана.
 */

import { api } from "@/lib/api";

export type PushState =
  | "unsupported"      // браузер не вміє push (або не https)
  | "ios-install"      // iPhone: спершу додати на головний екран
  | "denied"           // водій заборонив сповіщення в налаштуваннях
  | "off"              // можна увімкнути
  | "on";              // підписано

export const isIos = () =>
  typeof navigator !== "undefined" &&
  (/iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.userAgent.includes("Macintosh") && navigator.maxTouchPoints > 1));

export const isStandalone = () =>
  typeof window !== "undefined" &&
  (window.matchMedia?.("(display-mode: standalone)").matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true);

const pushSupported = () =>
  typeof window !== "undefined" && window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window &&
  "Notification" in window;

export function registerWorker(): Promise<ServiceWorkerRegistration | null> {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator) || !window.isSecureContext) {
    return Promise.resolve(null);
  }
  return navigator.serviceWorker.register("/d/sw.js", { scope: "/d/" }).catch(() => null);
}

function keyBytes(b64url: string): Uint8Array<ArrayBuffer> {
  const pad = "=".repeat((4 - (b64url.length % 4)) % 4);
  const raw = atob((b64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

function sameKey(sub: PushSubscription, key: Uint8Array): boolean {
  const current = sub.options.applicationServerKey;
  if (!current) return false;
  const a = new Uint8Array(current);
  return a.length === key.length && a.every((v, i) => v === key[i]);
}

/** Поточний стан push на цьому телефоні. Якщо підписка вже є — ще раз повідомити сервер (вхід міг змінитися). */
export async function pushState(token: string, serverKey: string | null): Promise<PushState> {
  if (!pushSupported()) return isIos() && !isStandalone() ? "ios-install" : "unsupported";
  if (Notification.permission === "denied") return "denied";
  const reg = await registerWorker();
  if (!reg) return "unsupported";
  const sub = await reg.pushManager.getSubscription();
  if (!sub || Notification.permission !== "granted") return "off";
  if (serverKey && !sameKey(sub, keyBytes(serverKey))) return "off";
  await api(`driver/${token}/push/subscribe`, { method: "POST", body: sub.toJSON() }).catch(() => undefined);
  return "on";
}

/** Кнопка «Увімкнути сповіщення»: дозвіл → підписка браузера → на сервер. Викликати з натиску кнопки. */
export async function enablePush(token: string, serverKey: string): Promise<PushState> {
  if (!pushSupported()) return isIos() && !isStandalone() ? "ios-install" : "unsupported";
  const permission = await Notification.requestPermission();
  if (permission !== "granted") return permission === "denied" ? "denied" : "off";
  const reg = await registerWorker();
  if (!reg) return "unsupported";
  await navigator.serviceWorker.ready;
  const key = keyBytes(serverKey);
  let sub = await reg.pushManager.getSubscription();
  if (sub && !sameKey(sub, key)) {
    await sub.unsubscribe();
    sub = null;
  }
  sub = sub ?? (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key }));
  await api(`driver/${token}/push/subscribe`, { method: "POST", body: sub.toJSON() });
  return "on";
}

export async function disablePush(token: string): Promise<PushState> {
  const reg = await registerWorker();
  const sub = await reg?.pushManager.getSubscription();
  if (sub) {
    await api(`driver/${token}/push/unsubscribe`, { method: "POST", body: { endpoint: sub.endpoint } }).catch(() => undefined);
    await sub.unsubscribe();
  }
  return "off";
}

// --- Звуковий сигнал на відкритій сторінці -----------------------------------------------------

let audio: AudioContext | null = null;

/** Браузер дозволяє звук лише після дотику до сторінки: готуємо звук на першому натиску. */
export function unlockSound() {
  try {
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    audio = audio ?? new Ctx();
    if (audio.state === "suspended") void audio.resume();
  } catch {
    /* звук недоступний — лишається банер і вібрація */
  }
}

/** Три гучні сигнали й вібрація — «заїжджайте», скасування, заміна. */
export function beep() {
  try {
    navigator.vibrate?.([400, 200, 400, 200, 400]);
  } catch {
    /* не всі телефони вміють вібрацію зі сторінки */
  }
  if (!audio || audio.state !== "running") return;
  const t0 = audio.currentTime;
  for (let i = 0; i < 3; i++) {
    const osc = audio.createOscillator();
    const gain = audio.createGain();
    osc.type = "square";
    osc.frequency.value = i % 2 ? 660 : 880;
    gain.gain.setValueAtTime(0.0001, t0 + i * 0.5);
    gain.gain.exponentialRampToValueAtTime(0.4, t0 + i * 0.5 + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + i * 0.5 + 0.35);
    osc.connect(gain).connect(audio.destination);
    osc.start(t0 + i * 0.5);
    osc.stop(t0 + i * 0.5 + 0.4);
  }
}
