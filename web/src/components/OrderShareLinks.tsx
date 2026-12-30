"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDateTime, fmtNum } from "@/lib/format";
import { useAccess } from "@/lib/session";
import type { OrderShareLinkRow, OrderShareState } from "@/lib/types";

/** Повна адреса посилання для копіювання (сервер віддає лише шлях /o/<код>). */
const fullUrl = (path: string) => `${window.location.origin}${path}`;

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/** Поле з посиланням і кнопкою «Скопіювати». Якщо буфер обміну недоступний — посилання виділяється вручну. */
function CopyField({ path, label }: { path: string; label: string }) {
  const url = fullUrl(path);
  const [copied, setCopied] = useState<boolean | null>(null);
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap gap-2">
        <input className="field min-w-0 flex-1 text-[12px]" readOnly value={url} aria-label={label}
          onFocus={(e) => e.currentTarget.select()} />
        <button type="button" className="btn" onClick={async () => setCopied(await copyText(url))}>
          {copied ? "Скопійовано ✓" : "Скопіювати"}
        </button>
      </div>
      {copied === false && <p className="text-[12px] text-red-700">Не вдалося скопіювати: виділіть посилання й скопіюйте вручну.</p>}
    </div>
  );
}

function statusLine(r: OrderShareLinkRow, orderId: number): React.ReactNode {
  if (r.status === "accepted") {
    return (
      <>
        погодив {r.accepted_company} {fmtDateTime(r.accepted_at)}
        {r.contract_id && <> · <Link href={`/cabinet/orders/${orderId}/contract/${r.contract_id}`} className="font-semibold">договір-заявка</Link></>}
      </>
    );
  }
  if (r.status === "revoked") return <>відкликано {fmtDateTime(r.revoked_at)}</>;
  if (r.status === "expired") return <>строк минув {fmtDateTime(r.expires_at)}</>;
  return <>діє до {fmtDateTime(r.expires_at)}</>;
}

/** Форма особистого посилання: ставка (з ПДВ, у одиницях замовлення), рейси, для кого, строк. */
function PersonalForm({ s, busy, onSubmit, onCancel }: {
  s: OrderShareState;
  busy: boolean;
  onSubmit: (body: { rate: string; trips: string; company_code: string; days: string }) => void;
  onCancel: () => void;
}) {
  const [rate, setRate] = useState(s.budget_rate ? String(s.budget_rate) : "");
  const [trips, setTrips] = useState(String(s.free_trips));
  const [code, setCode] = useState("");
  const [days, setDays] = useState(String(s.default_days));
  return (
    <form
      className="flex flex-wrap items-end gap-3 rounded border border-line bg-teal-light/40 p-2"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit({ rate, trips, company_code: code, days });
      }}
    >
      <label className="flex flex-col gap-0.5">
        <span className="label">Ставка з ПДВ, {s.rate_suffix}</span>
        <input className="field w-28 text-right" inputMode="decimal" required value={rate} onChange={(e) => setRate(e.target.value)} />
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Рейсів (вільно {s.free_trips})</span>
        <input className="field w-20 text-right" inputMode="numeric" required value={trips} onChange={(e) => setTrips(e.target.value)} />
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Для компанії (ЄДРПОУ)</span>
        <input className="field w-32" inputMode="numeric" placeholder="для будь-кого" value={code} onChange={(e) => setCode(e.target.value)} />
      </label>
      <label className="flex flex-col gap-0.5">
        <span className="label">Діє, днів</span>
        <input className="field w-16 text-right" inputMode="numeric" required value={days} onChange={(e) => setDays(e.target.value)} />
      </label>
      <button className="btn" disabled={busy}>{busy ? "Створюємо…" : "Створити посилання"}</button>
      <button type="button" className="btn-secondary" onClick={onCancel}>Скасувати</button>
      <p className="w-full text-[12px] text-quiet">
        Перевізник натисне «Погоджуюсь» — і одразу з’явиться договір-заявка на ці рейси за цією ставкою. Посилання
        одноразове, діє до {s.max_days} днів; його можна відкликати. Код ЄДРПОУ порожній — погодитися може будь-який
        акредитований перевізник, що відкриє посилання.
      </p>
    </form>
  );
}

/** «Поділитися» в картці замовлення (замовник): звичайне посилання для знайомих перевізників і особисті
 *  посилання з готовою ставкою. Замовлення однаково видно всім на карті — посилання лише швидкий шлях до нього. */
export default function OrderShareLinks({ orderId }: { orderId: number }) {
  const { data, reload } = useApi<OrderShareState>(`orders/${orderId}/share-links`);
  const { canWrite, tradeHint, can, seesMoney } = useAccess();
  const [state, setState] = useState<OrderShareState | null>(null);
  const [issued, setIssued] = useState<string | null>(null); // щойно створене особисте — показуємо один раз
  const [formOpen, setFormOpen] = useState(false);
  const [confirmReissue, setConfirmReissue] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const s = state ?? data;
  if (!s) return null;
  const canOpen = s.can_issue && canWrite && !tradeHint;
  const canPersonal = s.can_issue_personal && canWrite && !tradeHint && can("decide");
  if (!canOpen && !s.open && s.personal.length === 0) return null;

  async function post(path: string, body: object): Promise<OrderShareState | null> {
    setBusy(true);
    setError(null);
    try {
      const next = await api<OrderShareState>(path, { method: "POST", body });
      setState(next);
      reload();
      return next;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function createOpen(reissue = false) {
    const next = await post(`orders/${orderId}/share-links`, { kind: "open", reissue });
    setConfirmReissue(false);
    if (next?.issued_path) await copyText(fullUrl(next.issued_path));
  }

  return (
    <section className="sheet flex flex-col gap-3">
      <div>
        <h2 className="text-[13px] font-semibold text-plum">Поділитися замовленням</h2>
        <p className="text-[12px] text-quiet">
          Надішліть посилання знайомим перевізникам у Viber, Telegram чи e-mail. Замовлення й так бачать усі перевізники
          на карті й у «Доступних замовленнях» — посилання лише швидкий шлях до нього. Без входу перевізник бачить
          маршрут, дати, вантаж і ставку, без телефонів і приміток.
        </p>
      </div>

      <div className="flex flex-col gap-2">
        <h3 className="label">Звичайне посилання — перевізник подає свою пропозицію</h3>
        {s.open ? (
          <>
            <CopyField path={s.open.path} label="Посилання на замовлення" />
            <p className="text-[12px] text-quiet">Створено {fmtDateTime(s.open.created_at)}.</p>
            {canOpen && !confirmReissue && (
              <button type="button" className="btn-secondary self-start" disabled={busy} onClick={() => setConfirmReissue(true)}>
                Перевипустити посилання
              </button>
            )}
            {confirmReissue && (
              <div role="alertdialog" className="rounded border border-amber-200 bg-amber-50 p-2 text-[12px]">
                <p className="mb-2">Старе посилання перестане відкриватися в усіх, кому ви його надіслали.</p>
                <div className="flex gap-2">
                  <button type="button" className="btn" disabled={busy} onClick={() => createOpen(true)}>Так, перевипустити</button>
                  <button type="button" className="btn-secondary" onClick={() => setConfirmReissue(false)}>Скасувати</button>
                </div>
              </div>
            )}
          </>
        ) : canOpen ? (
          <button type="button" className="btn self-start" disabled={busy} onClick={() => createOpen()}>
            {busy ? "Створюємо…" : "Скопіювати посилання"}
          </button>
        ) : (
          <p className="text-[12px] text-quiet">Посилання видається, поки замовлення чекає пропозицій.</p>
        )}
      </div>

      <div className="flex flex-col gap-2 border-t border-line pt-3">
        <h3 className="label">Особисте посилання зі ставкою — перевізник лише натискає «Погоджуюсь»</h3>
        {issued && (
          <div className="flex flex-col gap-1 rounded border border-teal/40 bg-teal-light/40 p-2">
            <CopyField path={issued} label="Особисте посилання" />
            <p className="text-[12px]">
              <b>Скопіюйте й надішліть зараз:</b> повністю посилання показується лише один раз. Далі в списку видно
              лише його стан.
            </p>
          </div>
        )}
        {canPersonal && !formOpen && (
          <button type="button" className="btn-secondary self-start" onClick={() => { setFormOpen(true); setIssued(null); }}>
            Особисте посилання зі ставкою
          </button>
        )}
        {formOpen && (
          <PersonalForm s={s} busy={busy} onCancel={() => setFormOpen(false)}
            onSubmit={async (body) => {
              const next = await post(`orders/${orderId}/share-links`, { kind: "personal", ...body });
              if (next?.issued_path) {
                setIssued(next.issued_path);
                setFormOpen(false);
              }
            }} />
        )}
        {s.personal.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-[12px]">
              <thead>
                <tr className="text-left text-quiet">
                  <th className="py-1 pr-3 font-normal">Видано</th>
                  <th className="py-1 pr-3 font-normal">Умови</th>
                  <th className="py-1 pr-3 font-normal">Для кого</th>
                  <th className="py-1 pr-3 font-normal">Стан</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {s.personal.map((r) => (
                  <tr key={r.id} className="border-t border-line align-top">
                    <td className="py-1 pr-3 whitespace-nowrap">{fmtDateTime(r.created_at)}<div className="text-quiet">{r.created_by}</div></td>
                    <td className="py-1 pr-3 whitespace-nowrap">
                      {r.trips} рейс(ів){seesMoney && r.rate != null && <> × {fmtNum(r.rate)} {s.rate_suffix}</>}
                    </td>
                    <td className="py-1 pr-3">{r.company_code ? `ЄДРПОУ ${r.company_code}` : "будь-хто з посиланням"}</td>
                    <td className="py-1 pr-3">
                      <Badge code={r.status === "active" ? "pending" : r.status === "revoked" ? "withdrawn" : r.status}>
                        {r.status_display}
                      </Badge>{" "}
                      <span className="text-quiet">{statusLine(r, orderId)}</span>
                    </td>
                    <td className="py-1 text-right">
                      {r.status === "active" && canWrite && can("decide") && (
                        <button type="button" className="btn-secondary" disabled={busy}
                          onClick={() => post(`order-share-links/${r.id}/revoke`, {})}>
                          Відкликати
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
    </section>
  );
}
