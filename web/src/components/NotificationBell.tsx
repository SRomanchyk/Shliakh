"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { markAllRead, markRead, NOTICES_CHANGED, safeLink, type Notice, type NoticeList } from "@/lib/notifications";

const REFRESH_MS = 60_000;

/** Дзвіночок у шапці кабінету: лічильник непрочитаних і випадний список останніх сповіщень (С-4). */
export default function NotificationBell() {
  const router = useRouter();
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<Notice[] | null>(null);
  const box = useRef<HTMLDivElement>(null);

  const refreshCount = useCallback(() => {
    api<{ unread: number }>("notifications/unread")
      .then((r) => setUnread(r.unread))
      .catch(() => {}); // немає зв'язку — спробуємо за хвилину
  }, []);

  const loadList = useCallback(() => {
    api<NoticeList>("notifications")
      .then((r) => {
        setItems(r.items.slice(0, 10));
        setUnread(r.unread);
      })
      .catch(() => setItems([]));
  }, []);

  // Лічильник: одразу, кожні 60 с, при поверненні на вкладку й коли сповіщення прочитали деінде
  useEffect(() => {
    const first = setTimeout(refreshCount, 0);
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") refreshCount();
    }, REFRESH_MS);
    const onVisible = () => document.visibilityState === "visible" && refreshCount();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener(NOTICES_CHANGED, refreshCount);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener(NOTICES_CHANGED, refreshCount);
    };
  }, [refreshCount]);

  // Закрити список кліком поза ним або клавішею Esc
  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  function toggle() {
    if (!open) loadList();
    setOpen(!open);
  }

  async function follow(n: Notice) {
    setOpen(false);
    if (!n.read_at) {
      setUnread((u) => Math.max(u - 1, 0));
      markRead(n.id).catch(() => {});
    }
    const link = safeLink(n.link || "");
    if (link) router.push(link);
  }

  async function readAll() {
    await markAllRead().catch(() => {});
    setItems((list) => list?.map((n) => ({ ...n, read_at: n.read_at ?? new Date().toISOString() })) ?? null);
    setUnread(0);
  }

  return (
    <div ref={box} className="relative">
      <button
        onClick={toggle}
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={unread ? `Сповіщення: ${unread} непрочитаних` : "Сповіщення"}
        className="relative flex h-10 w-10 items-center justify-center rounded text-white hover:bg-plum-dark lg:h-7 lg:w-8"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
          <path d="M13.73 21a2 2 0 0 1-3.46 0" />
        </svg>
        {unread > 0 && (
          <span className="absolute -top-0.5 -right-0.5 min-w-4 rounded-full bg-red-600 px-1 text-center text-[10px] leading-4 font-semibold text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>

      {open && (
        <div className="fixed inset-x-2 top-12 z-[1100] rounded border sm:absolute sm:inset-x-auto sm:top-auto sm:right-0 sm:mt-1 sm:w-96 sm:max-w-[90vw] border-neutral-300 bg-white text-[13px] text-neutral-900 shadow-lg">
          <div className="flex items-center border-b border-neutral-200 px-3 py-1.5">
            <span className="font-semibold">Сповіщення</span>
            {unread > 0 && (
              <button onClick={readAll} className="ml-auto text-[12px] text-teal hover:underline pointer-coarse:py-2">
                Позначити всі прочитаними
              </button>
            )}
          </div>
          <ul className="max-h-[calc(100dvh-8rem)] overflow-y-auto sm:max-h-96">
            {items === null && <li className="px-3 py-4 text-quiet">Завантаження…</li>}
            {items?.length === 0 && <li className="px-3 py-4 text-quiet">Сповіщень поки немає.</li>}
            {items?.map((n) => (
              <li key={n.id}>
                <button
                  onClick={() => follow(n)}
                  className={`block w-full border-b border-neutral-100 px-3 py-2 text-left pointer-coarse:py-3 hover:bg-neutral-50 ${n.read_at ? "text-neutral-600" : ""} ${n.urgent ? "border-l-4 border-l-red-600 bg-red-50" : ""}`}
                >
                  <span className="flex items-center gap-2 text-[11px] text-quiet">
                    {!n.read_at && <span className="h-2 w-2 rounded-full bg-teal" aria-label="Непрочитане" />}
                    {n.urgent && <span className="font-semibold text-red-700">Терміново</span>}
                    <span>{n.kind_display}</span>
                    <span className="ml-auto">{fmtDateTime(n.created_at)}</span>
                  </span>
                  <span className={`mt-0.5 block ${n.read_at ? "" : "font-medium"}`}>{n.text}</span>
                </button>
              </li>
            ))}
          </ul>
          <Link
            href="/cabinet/notifications"
            onClick={() => setOpen(false)}
            className="block px-3 py-1.5 text-center text-[12px] text-teal hover:bg-neutral-50 pointer-coarse:py-3"
          >
            Усі сповіщення й налаштування
          </Link>
        </div>
      )}
    </div>
  );
}
