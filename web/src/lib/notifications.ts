"use client";

import { api } from "./api";

/** Сповіщення (С-4) — відповідь /api/notifications. */
export type Notice = {
  id: number;
  kind: string;
  kind_display: string;
  text: string;
  link: string;
  urgent: boolean;
  read_at: string | null;
  created_at: string;
};
export type NoticeList = { unread: number; items: Notice[] };

/** Подія у вікні: сповіщення прочитано на одній частині екрана — дзвіночок оновлює лічильник. */
export const NOTICES_CHANGED = "shliakh:notices-changed";

export function noticesChanged() {
  window.dispatchEvent(new Event(NOTICES_CHANGED));
}

/** Посилання сповіщення — лише на сторінку цього ж сайту (/cabinet/…), не «//чужий.сайт» і не javascript:. */
export function safeLink(link: string): string | null {
  return link.startsWith("/") && !link.startsWith("//") && !link.startsWith("/\\") ? link : null;
}

export async function markRead(id: number) {
  await api(`notifications/${id}/read`, { method: "POST" });
  noticesChanged();
}

export async function markAllRead() {
  await api("notifications/read-all", { method: "POST" });
  noticesChanged();
}
