"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import {
  ackCall, beep, CALL_KIND, disablePush, enablePush, isIos, isStandalone, onCallAck, pushState, registerWorker, startAlarm, stopAlarm,
  unlockSound, type PushState,
} from "@/lib/driverPush";
import { fmtDateTime } from "@/lib/format";

type Notice = {
  id: number; kind: string; text: string; url: string; sound: boolean; trip: number | null;
  created_at: string; read_at: string | null;
};
type Notices = { unread: Notice[]; recent: Notice[]; push_key: string; push_devices: number };

const POLL_MS = 20_000;
const REPEAT_SOUND_MS = 10 * 60 * 1000; // термінове непрочитане — нагадувати звуком 10 хв (виклик черги — без зупину)
const isCall = (n: Notice) => n.kind === CALL_KIND;
const HINT_KEY = "shliakh-driver-install-hint";

type InstallEvent = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> };

/** Сповіщення водію (рішення 29.12.2026): банер непрочитаних, звук для термінових, «прочитано»,
 *  опитування сервера, поки сторінка відкрита, і push на телефон зі сторінки, доданої на головний екран. */
export default function DriverNotices({ token, onNew }: { token: string; onNew: () => void }) {
  const [data, setData] = useState<Notices | null>(null);
  const [push, setPush] = useState<PushState | null>(null);
  const [pushBusy, setPushBusy] = useState(false);
  const [pushError, setPushError] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [showHowTo, setShowHowTo] = useState(false);
  const [hintHidden, setHintHidden] = useState(true);
  const [install, setInstall] = useState<InstallEvent | null>(null);
  const seen = useRef<Set<number> | null>(null);
  const onNewRef = useRef(onNew);
  useEffect(() => {
    onNewRef.current = onNew;
  }, [onNew]);

  const load = useCallback(async () => {
    try {
      const d = await api<Notices>(`driver/${token}/notices`);
      setData(d);
      const ids = new Set(d.unread.map((n) => n.id));
      const prev = seen.current;
      seen.current = new Set([...(prev ?? []), ...ids]);
      const fresh = prev ? d.unread.filter((n) => !prev.has(n.id)) : [];
      // Виклик «Заїжджайте!» звучить окремо й безперервно (нижче); решта термінових — при появі й далі 10 хв
      const urgentOld = d.unread.some((n) => n.sound && !isCall(n) && Date.now() - Date.parse(n.created_at) < REPEAT_SOUND_MS);
      if (fresh.some((n) => n.sound && !isCall(n)) || (prev && urgentOld)) beep();
      if (fresh.length) onNewRef.current(); // рейс міг змінитися: оновити дані сторінки
    } catch {
      /* немає зв'язку — спробуємо на наступному колі */
    }
  }, [token]);

  // Опитування, поки сторінка відкрита й видима; одразу — коли водій повернувся на сторінку чи прийшов push
  useEffect(() => {
    const first = window.setTimeout(load, 0);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") void load();
    };
    const onMessage = (e: MessageEvent) => {
      if (e.data?.type === "shliakh-push" || e.data?.type === "shliakh-push-open") void load();
      // Натиснули сповіщення з окремою адресою (наприклад, черга): перейти туди
      const url = e.data?.type === "shliakh-push-open" ? String(e.data.url || "") : "";
      if (url.startsWith("/d/") && url !== "/d/" && window.location.pathname !== url) window.location.assign(url);
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
    navigator.serviceWorker?.addEventListener("message", onMessage);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onVisible);
      navigator.serviceWorker?.removeEventListener("message", onMessage);
    };
  }, [load]);

  // Звук дозволено лише після дотику до сторінки
  useEffect(() => {
    const unlock = () => unlockSound();
    window.addEventListener("pointerdown", unlock);
    window.addEventListener("keydown", unlock);
    return () => {
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
    };
  }, []);

  // Стан push і підказка «Додати на головний екран»
  const pushKey = data?.push_key ?? null;
  useEffect(() => {
    if (!pushKey) return;
    let alive = true;
    void registerWorker();
    pushState(token, pushKey)
      .then((s) => alive && setPush(s))
      .catch(() => alive && setPush("unsupported"));
    return () => {
      alive = false;
    };
  }, [token, pushKey]);
  useEffect(() => {
    const t = window.setTimeout(() => {
      try {
        setHintHidden(isStandalone() || localStorage.getItem(HINT_KEY) === "hidden");
      } catch {
        setHintHidden(isStandalone());
      }
    }, 0);
    const onPrompt = (e: Event) => {
      e.preventDefault();
      setInstall(e as InstallEvent);
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    return () => {
      window.clearTimeout(t);
      window.removeEventListener("beforeinstallprompt", onPrompt);
    };
  }, []);

  async function markRead(ids?: number[]) {
    // «Прочитано» на виклику з черги — водій відповів: сигнал замовкає й у картці черги
    const calls = (data?.unread ?? []).filter((n) => isCall(n) && (!ids || ids.includes(n.id)));
    calls.forEach((n) => ackCall(n.created_at));
    setData((d) => d && {
      ...d,
      unread: ids ? d.unread.filter((n) => !ids.includes(n.id)) : [],
      recent: [...(ids ? d.unread.filter((n) => ids.includes(n.id)) : d.unread), ...d.recent],
    });
    await api(`driver/${token}/notices/read`, { method: "POST", body: ids ? { ids } : {} }).catch(() => undefined);
  }

  async function togglePush(on: boolean) {
    if (!pushKey) return;
    setPushBusy(true);
    setPushError(null);
    try {
      setPush(on ? await enablePush(token, pushKey) : await disablePush(token));
    } catch {
      setPushError("Не вдалося увімкнути сповіщення. Перевірте зв’язок і спробуйте ще раз.");
    } finally {
      setPushBusy(false);
    }
  }

  function hideHint() {
    setHintHidden(true);
    try {
      localStorage.setItem(HINT_KEY, "hidden");
    } catch {
      /* не критично */
    }
  }

  const unread = data?.unread ?? [];
  // Непрочитаний виклик з черги — сигнал без зупину, доки водій не натисне «Прочитано» чи «Заїжджаю»
  const callIds = unread.filter(isCall).map((n) => n.id).join(",");
  useEffect(() => {
    if (!callIds) return;
    startAlarm("notices");
    return () => stopAlarm("notices");
  }, [callIds]);
  // «Заїжджаю» в картці черги: виклики, зроблені до цієї миті, вважаються прочитаними
  useEffect(() => onCallAck((t) => {
    setData((d) => {
      if (!d) return d;
      const done = d.unread.filter((n) => isCall(n) && Date.parse(n.created_at) <= t + 60_000);
      if (!done.length) return d;
      const ids = done.map((n) => n.id);
      void api(`driver/${token}/notices/read`, { method: "POST", body: { ids } }).catch(() => undefined);
      return { ...d, unread: d.unread.filter((n) => !ids.includes(n.id)), recent: [...done, ...d.recent] };
    });
  }), [token]);
  const ios = typeof navigator !== "undefined" && isIos();

  return (
    <>
      {/* PWA: маніфест і значок лише на сторінках водія (React піднімає ці теги в <head>) */}
      <link rel="manifest" href={`/d/manifest.webmanifest?t=${encodeURIComponent(token)}`} />
      <link rel="apple-touch-icon" href="/d/apple-touch-icon.png" />
      <meta name="theme-color" content="#5f3f58" />
      <meta name="mobile-web-app-capable" content="yes" />
      <meta name="apple-mobile-web-app-capable" content="yes" />
      <meta name="apple-mobile-web-app-title" content="Шлях водій" />

      {unread.length > 0 && (
        <section role="alert" aria-live="assertive" className="flex flex-col gap-2">
          {unread.map((n) => (
            <div key={n.id} className={`rounded-lg border p-3 ${n.sound ? "border-red-300 bg-red-50 text-red-900" : "border-plum/30 bg-plum-light text-neutral-900"}`}>
              <div className="text-[12px] text-quiet">{fmtDateTime(n.created_at)}</div>
              <div className="text-[16px] font-semibold leading-snug">{n.text}</div>
              <button className="mt-2 h-11 w-full rounded-lg border border-edge bg-white text-[15px] font-semibold" onClick={() => markRead([n.id])}>
                Прочитано
              </button>
            </div>
          ))}
          {unread.length > 1 && (
            <button className="h-10 w-full rounded-lg border border-edge bg-white text-[14px]" onClick={() => markRead()}>
              Позначити всі прочитаними ({unread.length})
            </button>
          )}
        </section>
      )}

      {push && push !== "on" && (
        <section className="rounded-lg border border-teal/40 bg-white p-3 text-[14px]">
          <div className="font-semibold text-teal-dark">Сповіщення на телефон</div>
          {push === "off" && (
            <>
              <p className="mt-1">Диспетчер і склад зможуть викликати вас на завантаження, навіть коли сторінка закрита.</p>
              <button className="mt-2 h-12 w-full rounded-lg bg-teal text-[16px] font-semibold text-white disabled:opacity-50"
                disabled={pushBusy} onClick={() => togglePush(true)}>
                Увімкнути сповіщення
              </button>
            </>
          )}
          {push === "ios-install" && (
            <p className="mt-1">
              На iPhone сповіщення приходять лише зі сторінки на головному екрані (iOS 16.4 і новіше): у Safari натисніть
              «Поділитися» <b>⎋</b> → «На початковий екран» → «Додати». Потім відкрийте «Шлях водій» зі значка й натисніть
              «Увімкнути сповіщення».
            </p>
          )}
          {push === "denied" && (
            <p className="mt-1">
              Сповіщення заборонено в налаштуваннях телефона. Увімкніть їх: {ios ? "Параметри → Сповіщення → «Шлях водій»" : "налаштування браузера → Сайти → Сповіщення → дозволити для цього сайту"}.
            </p>
          )}
          {push === "unsupported" && (
            <p className="mt-1">
              Цей браузер не отримує сповіщення. Відкрийте посилання в Chrome (Android) або в Safari на iPhone і додайте
              сторінку на головний екран. Доки що — тримайте сторінку відкритою: нові сповіщення з’являться тут зі звуком.
            </p>
          )}
          {pushError && <p className="mt-1 text-red-700">{pushError}</p>}
        </section>
      )}

      {!hintHidden && (
        <section className="rounded-lg border border-line bg-white p-3 text-[14px]">
          <div className="flex items-start justify-between gap-2">
            <div className="font-semibold">Додайте сторінку на головний екран</div>
            <button className="text-[13px] text-quiet underline" onClick={hideHint}>Сховати</button>
          </div>
          <p className="mt-1">Тоді рейси відкриваються одним дотиком, як застосунок, і приходять сповіщення.</p>
          {install ? (
            <button className="mt-2 h-11 w-full rounded-lg bg-plum font-semibold text-white"
              onClick={async () => {
                await install.prompt();
                await install.userChoice.catch(() => undefined);
                setInstall(null);
              }}>
              Додати на головний екран
            </button>
          ) : (
            <button className="mt-1 text-[14px] text-plum underline" onClick={() => setShowHowTo((v) => !v)}>
              {showHowTo ? "Сховати інструкцію" : "Як це зробити"}
            </button>
          )}
          {showHowTo && (
            <div className="mt-2 flex flex-col gap-2 text-[13px]">
              <div>
                <b>Android (Chrome):</b> меню <b>⋮</b> праворуч угорі → «Додати на головний екран» або «Установити
                застосунок» → «Додати». Значок «Шлях водій» з’явиться на екрані.
              </div>
              <div>
                <b>iPhone (Safari):</b> кнопка «Поділитися» <b>⎋</b> унизу → «На початковий екран» → «Додати». Відкривайте
                рейси зі значка — лише так iPhone показує сповіщення (iOS 16.4 і новіше).
              </div>
            </div>
          )}
        </section>
      )}

      {data && data.recent.length > 0 && (
        <div className="text-[13px]">
          <button className="px-1 text-quiet underline" onClick={() => setShowHistory((v) => !v)}>
            {showHistory ? "Сховати попередні сповіщення" : `Попередні сповіщення (${data.recent.length})`}
          </button>
          {showHistory && (
            <ul className="mt-1 flex flex-col gap-1">
              {data.recent.map((n) => (
                <li key={n.id} className="rounded border border-line bg-white px-2 py-1">
                  <span className="text-quiet">{fmtDateTime(n.created_at)} · </span>{n.text}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {push === "on" && (
        <button className="self-start px-1 text-[12px] text-quiet underline disabled:opacity-50" disabled={pushBusy}
          onClick={() => togglePush(false)}>
          Сповіщення на телефон увімкнено · вимкнути
        </button>
      )}
    </>
  );
}
