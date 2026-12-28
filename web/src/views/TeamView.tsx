"use client";

import { useState } from "react";
import { Badge, ControlPanel, Empty, Loading } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { BLOCKED_HINT, useAccess } from "@/lib/session";
import { useAction } from "@/lib/useAction";

type Member = {
  id: number;
  name: string;
  email: string;
  phone: string;
  position: string;
  position_display: string;
  is_admin: boolean;
  /** «Має право підпису»: логіст підписує договір-заявку лише з цією позначкою. */
  can_sign?: boolean;
  is_active: boolean;
  is_me: boolean;
  created_at: string;
  last_login: string | null;
};
type Invitation = {
  id: number;
  email: string;
  position: string;
  position_display: string;
  invited_by: string;
  created_at: string;
  expires_at: string;
  status: "pending" | "expired" | "revoked" | "accepted";
  status_display: string;
};
type Team = {
  company: string;
  can_manage: boolean;
  positions: { value: string; label: string }[];
  members: Member[];
  invitations: Invitation[];
};

const INVITE_TONE: Record<Invitation["status"], string> = {
  pending: "pending",
  expired: "expired",
  revoked: "withdrawn",
  accepted: "accepted",
};

/** Форма запрошення. Посилання показуємо один раз — щоб надіслати самому, якщо лист не дійде. */
function InviteForm({ positions, onDone }: { positions: Team["positions"]; onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [position, setPosition] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [result, setResult] = useState<{ link: string; email: string; sent: boolean } | null>(null);
  const [copied, setCopied] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setProblem(null);
    try {
      const r = await api<{ path: string; email_sent: boolean }>("team/invite", { method: "POST", body: { email, position } });
      setResult({ link: `${window.location.origin}${r.path}`, email, sent: r.email_sent });
      setCopied(false);
      setEmail("");
      onDone();
    } catch (err) {
      setProblem(err instanceof ApiError ? err.message : "Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="sheet">
      <h2 className="mb-2 font-semibold">Запросити колегу</h2>
      <div className="grid gap-2 sm:grid-cols-[1fr_180px_auto] sm:items-end">
        <label className="block">
          <span className="label">E-mail</span>
          <input className="field w-full" type="email" required value={email} placeholder="name@company.ua"
            onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label className="block">
          <span className="label">Посада</span>
          <select className="field w-full" required value={position} onChange={(e) => setPosition(e.target.value)}>
            <option value="" disabled>Оберіть…</option>
            {positions.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
          </select>
        </label>
        <button className="btn" disabled={busy}>Запросити</button>
      </div>
      {problem && <p role="alert" className="mt-2 text-[12px] text-red-700">{problem}</p>}
      {result && (
        <div className="mt-3 rounded border border-teal bg-teal-light p-2 text-[12px]">
          <div className="mb-1">
            {result.sent ? `Лист із запрошенням надіслано на ${result.email}.` : `Лист на ${result.email} надіслати не вдалося.`}{" "}
            Можна також надіслати посилання самому (Viber, Telegram). Воно діє 7 днів і показується лише зараз:
          </div>
          <div className="flex items-center gap-2">
            <input className="field h-6 flex-1 text-[12px]" readOnly value={result.link} onFocus={(e) => e.target.select()} />
            <button type="button" className="btn h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3"
              onClick={() => navigator.clipboard.writeText(result.link).then(() => setCopied(true))}>
              {copied ? "Скопійовано" : "Копіювати"}
            </button>
          </div>
        </div>
      )}
    </form>
  );
}

/** С-2. Колеги компанії: список, запрошення, посада, права адміністратора, вимкнення доступу,
 *  звільнення (керує адміністратор компанії). Від посади залежать права (docs/roles-draft.md); позначку
 *  «має право підпису» для логіста бачить і ставить лише адміністратор. */
export default function TeamView() {
  const { data, error, loading, reload } = useApi<Team>("team");
  const act = useAction(reload);
  const { canWrite } = useAccess();

  function toggleAdmin(m: Member, isAdmin: boolean) {
    const question = isAdmin
      ? `Зробити ${m.name} адміністратором компанії? Адміністратор запрошує й звільняє колег і змінює їхні права.`
      : m.is_me
        ? "Зняти з себе права адміністратора? Ви більше не зможете керувати колегами."
        : `Зняти права адміністратора з ${m.name}?`;
    if (window.confirm(question)) act.run(`team/members/${m.id}/update`, { is_admin: isAdmin });
  }

  function toggleSign(m: Member, canSign: boolean) {
    const question = canSign
      ? `Надати ${m.name} право підписувати договори-заявки від імені компанії?`
      : `Зняти з ${m.name} право підпису договорів-заявок?`;
    if (window.confirm(question)) act.run(`team/members/${m.id}/update`, { can_sign: canSign });
  }

  if (!data) return <Loading error={error} loading={loading} />;
  const pending = data.invitations;
  // Заблокована компанія лише переглядає: кнопки керування ховаємо навіть адміністраторові
  const manage = data.can_manage && canWrite;

  return (
    <>
      <ControlPanel title="Колеги">
        <span className="text-[12px] text-quiet">{data.company}</span>
      </ControlPanel>
      <div className="grid gap-3 p-3 sm:gap-4 sm:p-4">
        {!canWrite && <p className="text-[12px] text-quiet">{BLOCKED_HINT}.</p>}
        {canWrite && !manage && (
          <p className="text-[12px] text-quiet">
            Запрошувати й звільняти колег, змінювати посади й права може адміністратор вашої компанії.
          </p>
        )}
        <p className="text-[12px] text-quiet">
          Права за посадою: <b>керівник</b> — усе; <b>логіст</b> — замовлення, пропозиції, рейси, суми (договір
          підписує лише з правом підпису); <b>диспетчер</b> — пропозиції, рейси, автопарк і точки, без сум;{" "}
          <b>бухгалтер</b> — суми, рахунки, резерв оплати, документи. Якщо в компанії працює одна людина, їй можна все.
          Реквізити й колег змінює адміністратор компанії.
        </p>
        {manage && <InviteForm positions={data.positions} onDone={reload} />}
        {act.error && <p role="alert" className="text-[12px] text-red-700">{act.error}</p>}

        <section className="sheet p-0">
          <div className="overflow-x-auto">
          <table className="list min-w-[600px]">
            <thead>
              <tr>
                <th>Працівник</th>
                <th>Посада</th>
                <th>Доступ</th>
                <th>Востаннє входив</th>
                {manage && <th />}
              </tr>
            </thead>
            <tbody>
              {data.members.map((m) => (
                <tr key={m.id} className={m.is_active ? "" : "text-quiet"}>
                  <td>
                    <span className="font-medium">{m.name}</span>
                    {m.is_me && <span className="text-quiet"> (ви)</span>}
                    <div className="text-[12px] text-quiet">{m.email}{m.phone ? ` · ${m.phone}` : ""}</div>
                  </td>
                  <td>
                    {manage ? (
                      <div className="flex flex-col gap-1">
                        <select className="field h-7 w-40 text-[12px]" aria-label={`Посада: ${m.name}`} value={m.position}
                          disabled={act.busy} onChange={(e) => act.run(`team/members/${m.id}/update`, { position: e.target.value })}>
                          {data.positions.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
                        </select>
                        <label className="flex items-center gap-1 text-[12px]">
                          <input type="checkbox" checked={m.is_admin} disabled={act.busy}
                            onChange={(e) => toggleAdmin(m, e.target.checked)} />
                          адміністратор компанії
                        </label>
                        {m.position === "logist" && (
                          <label className="flex items-center gap-1 text-[12px]" title="Логіст підписує договір-заявку лише з цією позначкою; керівник — завжди">
                            <input type="checkbox" checked={!!m.can_sign} disabled={act.busy}
                              onChange={(e) => toggleSign(m, e.target.checked)} />
                            має право підпису
                          </label>
                        )}
                      </div>
                    ) : (
                      <>
                        {m.position_display}
                        {m.is_admin && <div className="text-[12px] text-quiet">адміністратор компанії</div>}
                      </>
                    )}
                  </td>
                  <td>
                    {m.is_active ? <Badge code="approved">активний</Badge> : <Badge code="withdrawn">вимкнено</Badge>}
                  </td>
                  <td className="whitespace-nowrap">{m.last_login ? fmtDateTime(m.last_login, true) : "—"}</td>
                  {manage && (
                    <td className="text-right">
                      {!m.is_me && (
                        <div className="flex justify-end gap-1">
                          {m.is_active ? (
                            <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" disabled={act.busy}
                              onClick={() => window.confirm(`Вимкнути доступ: ${m.name}? Людина більше не зможе увійти в кабінет компанії.`)
                                && act.run(`team/members/${m.id}/disable`)}>
                              Вимкнути доступ
                            </button>
                          ) : (
                            <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" disabled={act.busy}
                              onClick={() => act.run(`team/members/${m.id}/enable`)}>
                              Увімкнути доступ
                            </button>
                          )}
                          <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3 text-red-700" disabled={act.busy}
                            onClick={() => window.confirm(
                              `Звільнити ${m.name} з компанії ${data.company}?\n\nЛюдина зникне зі списку колег і більше не зможе ` +
                              "увійти в кабінет вашої компанії. Її обліковий запис лишиться: згодом її можна запросити знову " +
                              "або вона зможе працювати в іншій компанії.",
                            ) && act.run(`team/members/${m.id}/dismiss`)}>
                            Звільнити
                          </button>
                        </div>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </section>

        <section className="sheet">
          <h2 className="mb-2 font-semibold">Запрошення</h2>
          {pending.length ? (
            <div className="overflow-x-auto">
            <table className="list min-w-[520px]">
              <thead>
                <tr>
                  <th>E-mail</th>
                  <th>Посада</th>
                  <th>Запросив</th>
                  <th>Діє до</th>
                  <th>Стан</th>
                  {manage && <th />}
                </tr>
              </thead>
              <tbody>
                {pending.map((i) => (
                  <tr key={i.id}>
                    <td>{i.email}</td>
                    <td>{i.position_display}</td>
                    <td>
                      {i.invited_by || "—"}
                      <div className="text-[11px] text-quiet">{fmtDateTime(i.created_at)}</div>
                    </td>
                    <td className="whitespace-nowrap">{fmtDateTime(i.expires_at, true)}</td>
                    <td><Badge code={INVITE_TONE[i.status]}>{i.status_display}</Badge></td>
                    {manage && (
                      <td className="text-right">
                        {i.status === "pending" && (
                          <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" disabled={act.busy}
                            onClick={() => window.confirm(`Відкликати запрошення для ${i.email}?`) && act.run(`team/invitations/${i.id}/revoke`)}>
                            Відкликати
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          ) : (
            <Empty>Неприйнятих запрошень немає.</Empty>
          )}
        </section>
      </div>
    </>
  );
}
