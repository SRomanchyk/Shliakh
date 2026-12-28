"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ControlPanel, Empty, LoadMore, Loading } from "@/components/ui";
import { api, ApiError, useApi, usePagedList } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { markAllRead, markRead, NOTICES_CHANGED, safeLink, type Notice, type NoticeList } from "@/lib/notifications";

type Settings = { email: boolean; address: string };
const pickItems = (d: NoticeList & { count: number }) => ({ rows: d.items, count: d.count });

/** С-4. Усі мої сповіщення (по 50, «Показати ще» — давніші) і перемикач «надсилати на e-mail». */
export default function NotificationsView() {
  const router = useRouter();
  const list = usePagedList<Notice, NoticeList & { count: number }>("notifications", pickItems);
  const settings = useApi<Settings>("notifications/settings");
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const { reload } = list;

  // Прочитали в дзвіночку — оновити й цей список
  useEffect(() => {
    window.addEventListener(NOTICES_CHANGED, reload);
    return () => window.removeEventListener(NOTICES_CHANGED, reload);
  }, [reload]);

  async function toggleEmail(email: boolean) {
    setSaving(true);
    setProblem(null);
    try {
      await api("notifications/settings", { method: "POST", body: { email } });
      settings.reload();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
    } finally {
      setSaving(false);
    }
  }

  async function open(n: Notice) {
    if (!n.read_at) await markRead(n.id).catch(() => {});
    const link = safeLink(n.link || "");
    if (link) router.push(link);
  }

  const data = list.data && { unread: list.data.unread, items: list.rows };
  return (
    <div>
      <ControlPanel title="Сповіщення">
        {data && data.unread > 0 && (
          <button className="btn-secondary" onClick={() => markAllRead().catch(() => {})}>
            Позначити всі прочитаними
          </button>
        )}
      </ControlPanel>

      <div className="space-y-3 p-3">
        <section className="sheet p-3">
          <h2 className="mb-1 font-semibold">Листи на e-mail</h2>
          {settings.data ? (
            <label className="flex items-center gap-2 pointer-coarse:py-1">
              <input
                className="h-4 w-4 shrink-0 pointer-coarse:h-6 pointer-coarse:w-6"
                type="checkbox"
                checked={settings.data.email}
                disabled={saving}
                onChange={(e) => toggleEmail(e.target.checked)}
              />
              <span>
                Надсилати сповіщення на <b>{settings.data.address}</b>
              </span>
            </label>
          ) : (
            <Loading error={settings.error} loading />
          )}
          <p className="mt-1 text-[12px] text-quiet">
            У кабінеті сповіщення з’являються завжди. Лист дублює їх на пошту — зручно, коли кабінет закрито.
          </p>
          {problem && <p role="alert" className="mt-1 text-red-700">{problem}</p>}
        </section>

        <section className="sheet">
          <Loading error={list.error} loading={list.loading && !data} />
          {data && data.items.length === 0 && <Empty>Сповіщень поки немає.</Empty>}
          {data && data.items.length > 0 && (
            <>
            {/* Телефон — стрічка сповіщень */}
            <ul className="divide-y divide-line sm:hidden">
              {data.items.map((n) => (
                <li key={n.id}>
                  <button
                    onClick={() => open(n)}
                    className={`block w-full px-1 py-2.5 text-left ${n.urgent ? "border-l-4 border-l-red-600 bg-red-50 pl-2" : ""} ${n.read_at ? "text-neutral-600" : "font-medium"}`}
                  >
                    <span className="flex items-center gap-1.5 text-[11px] font-normal text-quiet">
                      {!n.read_at && <span className="h-2 w-2 shrink-0 rounded-full bg-teal" aria-label="Непрочитане" />}
                      {n.urgent && <span className="font-semibold text-red-700">Терміново</span>}
                      <span>{n.kind_display}</span>
                      <span className="ml-auto whitespace-nowrap">{fmtDateTime(n.created_at)}</span>
                    </span>
                    <span className="mt-0.5 block">{n.text}</span>
                  </button>
                </li>
              ))}
            </ul>
            <table className="list hidden sm:table">
              <thead>
                <tr>
                  <th className="w-28">Коли</th>
                  <th className="w-44">Подія</th>
                  <th>Текст</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((n) => (
                  <tr
                    key={n.id}
                    onClick={() => open(n)}
                    className={`cursor-pointer ${n.urgent ? "bg-red-50" : ""} ${n.read_at ? "text-neutral-600" : "font-medium"}`}
                  >
                    <td className="whitespace-nowrap">{fmtDateTime(n.created_at)}</td>
                    <td>
                      <span className="flex items-center gap-1.5">
                        {!n.read_at && <span className="h-2 w-2 shrink-0 rounded-full bg-teal" aria-label="Непрочитане" />}
                        {n.urgent && <span className="font-semibold text-red-700">⚠</span>}
                        {n.kind_display}
                      </span>
                    </td>
                    <td>{n.text}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <LoadMore shown={data.items.length} total={list.count} hasMore={list.hasMore} loading={list.loading} onMore={list.more} />
            </>
          )}
        </section>
      </div>
    </div>
  );
}
