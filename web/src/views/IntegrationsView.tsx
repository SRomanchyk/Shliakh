"use client";

import { useState } from "react";
import CompanyTabs from "@/components/CompanyTabs";
import { Dialog, Problem } from "@/components/FormKit";
import { Badge, ControlPanel, Empty, Loading } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { CanDo, useAccess, useSession } from "@/lib/session";
import type { IntegrationsOverview, IntegrationWebhook } from "@/lib/types";

const STATE_TONE: Record<string, string> = { pending: "pending", sent: "approved", failed: "expired" };

function errorText(e: unknown) {
  return e instanceof ApiError ? e.message : "Немає зв’язку із сервером.";
}

/** Секрет, який показується лише один раз: кнопка «Скопіювати» і попередження. */
function SecretOnce({ title, secret, hint, onClose }: { title: string; secret: string; hint: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <Dialog title={title} onClose={onClose} footer={<button className="btn" onClick={onClose}>Я зберіг, закрити</button>}>
      <p className="mb-2">{hint}</p>
      <p className="mb-2 font-semibold text-red-800">
        Скопіюйте зараз: після закриття вікна його більше не покаже ні кабінет, ні оператор платформи.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <code className="block min-w-0 flex-1 break-all rounded border border-line bg-neutral-50 px-2 py-1.5 text-[12px]">{secret}</code>
        <button
          type="button"
          className="btn-secondary"
          onClick={() => navigator.clipboard?.writeText(secret).then(() => setCopied(true))}
        >
          {copied ? "Скопійовано" : "Скопіювати"}
        </button>
      </div>
    </Dialog>
  );
}

function WebhookDialog({
  events,
  webhook,
  onClose,
  onSaved,
}: {
  events: IntegrationsOverview["events"];
  webhook: IntegrationWebhook | null;
  onClose: () => void;
  onSaved: (secret: string | null) => void;
}) {
  const [url, setUrl] = useState(webhook?.url ?? "https://");
  const [chosen, setChosen] = useState<string[]>(webhook?.events ?? events.map((e) => e.value));
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setProblem(null);
    try {
      if (webhook) {
        await api(`integrations/webhooks/${webhook.id}`, { method: "PATCH", body: { url, events: chosen } });
        onSaved(null);
      } else {
        const r = await api<{ secret: string }>("integrations/webhooks", { method: "POST", body: { url, events: chosen } });
        onSaved(r.secret);
      }
    } catch (e) {
      setProblem(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      title={webhook ? "Змінити підписку на події" : "Нова підписка на події"}
      onClose={onClose}
      footer={
        <>
          <button className="btn" disabled={busy || !chosen.length} onClick={save}>{busy ? "Зберігаю…" : "Зберегти"}</button>
          <button className="btn-secondary" onClick={onClose}>Скасувати</button>
        </>
      }
    >
      <Problem text={problem} />
      <label className="block">
        <span className="label">Адреса вашої системи (лише https://)</span>
        <input className="field w-full" value={url} onChange={(e) => setUrl(e.target.value)} maxLength={500}
          placeholder="https://erp.example.com/shliakh/events" />
      </label>
      <p className="mt-1 text-[12px] text-quiet">
        Сюди платформа надсилатиме короткі повідомлення «що сталося» (рейс змінив статус, виставлено рахунок…).
        Подробиці ваша система забирає ключем API. Внутрішні адреси (localhost, 10.x, 192.168.x) заборонені.
      </p>
      <fieldset className="mt-3">
        <legend className="label mb-1">Події</legend>
        {events.map((e) => (
          <label key={e.value} className="flex items-center gap-2 py-0.5">
            <input
              type="checkbox"
              checked={chosen.includes(e.value)}
              onChange={(ev) => setChosen((c) => (ev.target.checked ? [...c, e.value] : c.filter((x) => x !== e.value)))}
            />
            {e.label} <span className="text-[11px] text-quiet">{e.value}</span>
          </label>
        ))}
      </fieldset>
    </Dialog>
  );
}

/** «Компанія → Інтеграції»: ключі API для облікової системи, підписки на події, журнал відправлень. */
export default function IntegrationsView() {
  const { company } = useSession();
  const { can } = useAccess();
  const { data, error, loading, reload } = useApi<IntegrationsOverview>(can("team") ? "integrations" : null);
  const [keyName, setKeyName] = useState("");
  const [secret, setSecret] = useState<{ title: string; value: string; hint: string } | null>(null);
  const [editing, setEditing] = useState<IntegrationWebhook | "new" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setProblem(null);
    try {
      await fn();
      reload();
    } catch (e) {
      setProblem(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const createKey = (e: React.FormEvent) => {
    e.preventDefault();
    run(async () => {
      const r = await api<{ secret: string }>("integrations/keys", { method: "POST", body: { name: keyName } });
      setKeyName("");
      setSecret({
        title: "Новий ключ API",
        value: r.secret,
        hint: "Вставте цей ключ у налаштування обміну вашої облікової системи (заголовок Authorization: Api-Key …).",
      });
    });
  };

  const eventLabel = (code: string) => data?.events.find((e) => e.value === code)?.label ?? code;

  return (
    <>
      <ControlPanel crumbs={[{ label: "Компанія", href: "/cabinet/company" }]} title="Інтеграції" />
      <CompanyTabs active="integrations" />
      {!can("team") ? (
        <p className="p-4 text-quiet">Інтеграції налаштовує лише адміністратор компанії.</p>
      ) : !data ? (
        <Loading error={error} loading={loading} />
      ) : (
        <div className="grid gap-3 p-3 sm:gap-4 sm:p-4">
          <section className="sheet">
            <h2 className="mb-1 font-semibold">Навіщо це</h2>
            <p className="text-[13px]">
              Тут {company.title} підключає свою облікову систему — BAS / 1С, M.E.Doc, Odoo, SAP чи власну ERP, — щоб
              рейси, вагу з талонів, рахунки й акти не переносити вручну. Ваша система сама забирає дані за ключем
              (лише читання, лише дані вашої компанії) і може отримувати повідомлення про події.
            </p>
            <p className="mt-2 text-[12px] text-quiet">
              Опис формату для вашого програміста чи інтегратора 1С — у документації платформи (розділ «Облікові
              системи»). Адреса даних: <code>/api/v1/</code>.
            </p>
          </section>

          {problem && <p role="alert" className="text-red-700">{problem}</p>}

          <section className="sheet">
            <h2 className="mb-1 font-semibold">Ключі API</h2>
            <p className="mb-3 text-[12px] text-quiet">
              Ключ — як пароль для програми. Створюйте окремий ключ для кожної системи; якщо ключ потрапив не туди —
              відкличте його, і він перестане діяти одразу.
            </p>
            {data.keys.length ? (
              <div className="overflow-x-auto">
                <table className="list min-w-[640px]">
                  <thead>
                    <tr><th>Назва</th><th>Ключ</th><th>Права</th><th>Створено</th><th>Востаннє використано</th><th /></tr>
                  </thead>
                  <tbody>
                    {data.keys.map((k) => (
                      <tr key={k.id} className={k.is_active ? "" : "text-quiet"}>
                        <td>{k.name}</td>
                        <td><code>{k.prefix}…</code></td>
                        <td>{k.scope_display}</td>
                        <td>{fmtDateTime(k.created_at, true)}{k.created_by && <div className="text-[11px] text-quiet">{k.created_by}</div>}</td>
                        <td>{k.last_used_at ? fmtDateTime(k.last_used_at, true) : "ще не використовувався"}</td>
                        <td className="text-right">
                          {k.is_active ? (
                            <CanDo hide>
                              <button className="btn-secondary h-6 px-2 text-[12px]" disabled={busy}
                                onClick={() => confirm(`Відкликати ключ «${k.name}»? Система, що ним користується, втратить доступ.`)
                                  && run(() => api(`integrations/keys/${k.id}/revoke`, { method: "POST" }))}>
                                Відкликати
                              </button>
                            </CanDo>
                          ) : (
                            <Badge code="expired">відкликано {fmtDateTime(k.revoked_at, true)}</Badge>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>Ключів ще немає.</Empty>
            )}
            <CanDo>
              <form onSubmit={createKey} className="mt-3 flex flex-wrap items-end gap-2 border-t border-line pt-3">
                <label className="block min-w-60 flex-1">
                  <span className="label">Назва нового ключа</span>
                  <input className="field w-full" value={keyName} onChange={(e) => setKeyName(e.target.value)} maxLength={100}
                    placeholder="Напр. «BAS Бухгалтерія, головний офіс»" />
                </label>
                <button className="btn" disabled={busy || keyName.trim().length < 2}>Створити ключ (лише читання)</button>
              </form>
            </CanDo>
          </section>

          <section className="sheet">
            <div className="mb-1 flex items-center">
              <h2 className="font-semibold">Події для вашої системи</h2>
              <span className="ml-auto">
                <CanDo hide>
                  <button className="btn-secondary h-6 px-2 text-[12px]" onClick={() => setEditing("new")}>Додати підписку</button>
                </CanDo>
              </span>
            </div>
            {!data.webhooks_enabled && (
              <p className="mb-2 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-[12px] text-amber-900">
                Відправку подій на платформі поки вимкнено: підписки можна налаштувати заздалегідь, події
                накопичуються в журналі зі станом «очікує» й підуть, щойно оператор увімкне відправку.
              </p>
            )}
            <p className="mb-3 text-[12px] text-quiet">
              Кожне повідомлення підписане секретом підписки (HMAC-SHA256, заголовок X-Shliakh-Signature) — ваша
              система перевіряє, що його справді надіслала платформа.
            </p>
            {data.webhooks.length ? (
              <div className="overflow-x-auto">
                <table className="list min-w-[640px]">
                  <thead><tr><th>Адреса</th><th>Події</th><th>Секрет</th><th>Стан</th><th /></tr></thead>
                  <tbody>
                    {data.webhooks.map((w) => (
                      <tr key={w.id}>
                        <td className="break-all">{w.url}</td>
                        <td className="text-[12px]">{w.events.map(eventLabel).join(", ")}</td>
                        <td><code>{w.secret_hint}…</code></td>
                        <td>
                          <label className="flex items-center gap-1.5">
                            <input type="checkbox" checked={w.is_active} disabled={busy}
                              onChange={(e) => run(() => api(`integrations/webhooks/${w.id}`, { method: "PATCH", body: { is_active: e.target.checked } }))} />
                            {w.is_active ? "увімкнено" : "вимкнено"}
                          </label>
                        </td>
                        <td className="whitespace-nowrap text-right">
                          <CanDo hide>
                            <button className="btn-secondary mr-1 h-6 px-2 text-[12px]" onClick={() => setEditing(w)}>Змінити</button>
                            <button className="btn-secondary mr-1 h-6 px-2 text-[12px]" disabled={busy}
                              onClick={() => confirm("Створити новий секрет? Старий перестане діяти одразу.") && run(async () => {
                                const r = await api<{ secret: string }>(`integrations/webhooks/${w.id}/secret`, { method: "POST" });
                                setSecret({ title: "Новий секрет підпису", value: r.secret, hint: "Вставте його в налаштування вашої системи замість старого." });
                              })}>
                              Новий секрет
                            </button>
                            <button className="btn-secondary h-6 px-2 text-[12px]" disabled={busy}
                              onClick={() => confirm(`Видалити підписку ${w.url}?`) && run(() => api(`integrations/webhooks/${w.id}`, { method: "DELETE" }))}>
                              Видалити
                            </button>
                          </CanDo>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>Підписок ще немає.</Empty>
            )}
          </section>

          <section className="sheet">
            <h2 className="mb-1 font-semibold">Журнал відправлень</h2>
            <p className="mb-3 text-[12px] text-quiet">Останні {data.deliveries.length || ""} подій для вашої компанії.</p>
            {data.deliveries.length ? (
              <div className="overflow-x-auto">
                <table className="list min-w-[720px]">
                  <thead><tr><th>Коли</th><th>Подія</th><th>Куди</th><th>Стан</th><th>Спроб</th><th>Примітка</th></tr></thead>
                  <tbody>
                    {data.deliveries.map((d) => (
                      <tr key={d.id}>
                        <td className="whitespace-nowrap">{fmtDateTime(d.created_at)}</td>
                        <td>{d.event_display}</td>
                        <td className="break-all text-[12px]">{d.url}</td>
                        <td><Badge code={STATE_TONE[d.state] ?? d.state}>{d.state_display}</Badge></td>
                        <td>{d.attempts}</td>
                        <td className="text-[12px]">
                          {d.state === "sent" ? fmtDateTime(d.sent_at) : d.last_error}
                          {d.state === "pending" && d.attempts > 0 && <div className="text-quiet">наступна спроба {fmtDateTime(d.next_attempt_at)}</div>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty>Подій ще не було.</Empty>
            )}
          </section>
        </div>
      )}
      {editing && data && (
        <WebhookDialog
          events={data.events}
          webhook={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(s) => {
            setEditing(null);
            reload();
            if (s) setSecret({ title: "Секрет підпису подій", value: s, hint: "Ваша система перевіряє ним підпис кожного повідомлення від платформи." });
          }}
        />
      )}
      {secret && <SecretOnce title={secret.title} secret={secret.value} hint={secret.hint} onClose={() => setSecret(null)} />}
    </>
  );
}
