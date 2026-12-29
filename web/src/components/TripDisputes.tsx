"use client";

import { useState } from "react";
import { Badge } from "@/components/ui";
import { fmtDateTime, fmtUah } from "@/lib/format";
import { useAccess } from "@/lib/session";
import type { Dispute, TripDetail } from "@/lib/types";
import { useAction } from "@/lib/useAction";

/** Одна дія в спорі: кнопка або форма з поясненням і (для відповіді) файлами-доказами. */
function DisputeActions({ d, onDone }: { d: Dispute; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const [mode, setMode] = useState<null | "disagree" | "object">(null);
  const [text, setText] = useState("");
  const [files, setFiles] = useState<FileList | null>(null);
  const a = d.actions;
  if (!a.respond && !a.escalate && !a.accept && !a.object) return null;

  function respond(agree: boolean) {
    const body = new FormData();
    body.append("agree", agree ? "true" : "false");
    body.append("text", text);
    Array.from(files ?? []).forEach((f) => body.append("files", f));
    run(`disputes/${d.id}/respond`, body);
  }

  return (
    <div className="mt-1 flex flex-col gap-2 border-t border-line pt-2">
      {mode ? (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (mode === "disagree") respond(false);
            else run(`disputes/${d.id}/object`, { text });
          }}
        >
          <label className="flex flex-col gap-0.5">
            <span className="label">{mode === "disagree" ? "Чому ви не згодні" : "Чому ви не приймаєте рішення"}</span>
            <textarea className="field h-16 py-1" required minLength={5} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          {mode === "disagree" && (
            <label className="flex flex-col gap-0.5">
              <span className="label">Ваші докази (фото, PDF), до 10 файлів</span>
              <input type="file" multiple accept="image/*,.pdf,.doc,.docx,.xls,.xlsx,.txt" onChange={(e) => setFiles(e.target.files)} />
            </label>
          )}
          <div className="flex gap-2">
            <button className="btn justify-center" disabled={busy}>{mode === "disagree" ? "Надіслати — спір піде оператору" : "Не приймаю рішення"}</button>
            <button type="button" className="btn-secondary justify-center" onClick={() => setMode(null)}>Скасувати</button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap gap-2">
          {a.respond && (
            <>
              <button className="btn" disabled={busy} onClick={() => window.confirm("Погодитися з вимогою? Спір буде врегульовано.") && respond(true)}>
                Згоден з вимогою
              </button>
              <button className="btn-secondary" disabled={busy} onClick={() => setMode("disagree")}>Не згоден</button>
            </>
          )}
          {a.accept && <button className="btn" disabled={busy} onClick={() => run(`disputes/${d.id}/accept`)}>Прийняти рішення</button>}
          {a.object && <button className="btn-secondary" disabled={busy} onClick={() => setMode("object")}>Заперечити рішення</button>}
          {a.escalate && (
            <button className="btn-secondary" disabled={busy} onClick={() => window.confirm("Передати спір оператору, не чекаючи відповіді?") && run(`disputes/${d.id}/escalate`)}>
              Передати оператору
            </button>
          )}
        </div>
      )}
      {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
    </div>
  );
}

/** Що зараз відбувається в спорі — одним рядком. */
function Stage({ d }: { d: Dispute }) {
  switch (d.state) {
    case "open":
      return <>Чекаємо відповіді: {d.respondent_company.title} — до {fmtDateTime(d.response_due_at, true)}. Без відповіді спір перейде до оператора.</>;
    case "escalated":
    case "review":
      return <>Розглядає оператор платформи{d.escalation_reason_display ? ` (${d.escalation_reason_display.toLowerCase()})` : ""}.</>;
    case "decided":
      return <>Рішення оператора рекомендаційне: заперечити можна до {fmtDateTime(d.acceptance_due_at, true)}, інакше воно вважається прийнятим.</>;
    default:
      return <>Закрито {fmtDateTime(d.resolved_at, true)}.</>;
  }
}

/** Спори за рейсом (ОП-3): позначка рейсу, а не статус — рейс іде далі своїми кроками.
 *  Видно всім учасникам рейсу; суми — лише тим, хто їх бачить. */
export default function TripDisputes({ t, onDone }: { t: TripDetail; onDone: () => void }) {
  const { canWrite } = useAccess();
  const active = t.disputes.some((d) => d.is_active);
  return (
    <section className={`sheet ${active ? "border-red-300" : ""}`}>
      <h2 className="mb-1 text-[13px] font-semibold text-plum">Спори</h2>
      {active && (
        <p className="mb-2 text-[12px] text-quiet">
          Рейс триває. {t.disputed_amount != null && `На час спору заморожено ${fmtUah(t.disputed_amount)} — лише сума вимог, не весь резерв. `}
          Сума рахунку на фрахт не змінюється.
        </p>
      )}
      <ul className="flex flex-col divide-y divide-line">
        {t.disputes.map((d) => (
          <li key={d.id} className="flex flex-col gap-1 py-2 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-center gap-2">
              <Badge code={d.state}>{d.state_display}</Badge>
              <span className="font-semibold">{d.reason_display}</span>
              <span className="ml-auto text-[12px] text-quiet">{fmtDateTime(d.created_at)}</span>
            </div>
            <div className="text-[12px] text-quiet">
              Відкрив: {d.opened_role_display.toLowerCase()}, {d.opened_company.title}
              {d.claim_amount != null && ` · вимога ${fmtUah(d.claim_amount)}${d.claim_computed ? " (пораховано системою)" : ""}`}
            </div>
            <div className="whitespace-pre-line">{d.description}</div>
            {d.attachments.length > 0 && (
              <div className="flex flex-wrap gap-x-3 text-[12px]">
                {d.attachments.map((f) => (
                  <a key={f.id} href={f.url} target="_blank" rel="noreferrer" className="text-teal underline" title={`${f.company}, ${fmtDateTime(f.created_at)}`}>
                    {f.name}
                  </a>
                ))}
              </div>
            )}
            {d.response && (
              <div className="rounded border border-line px-2 py-1.5">
                <div className="label">Відповідь · {d.responded_company} · {fmtDateTime(d.responded_at)}</div>
                <div>{d.response_display}{d.response_text && `: ${d.response_text}`}</div>
              </div>
            )}
            {d.resolution && (
              <div className="mt-1 rounded border border-line bg-neutral-50 px-2 py-1.5">
                <div className="label">
                  Рішення оператора · {fmtDateTime(d.decided_at)}
                  {d.decision_amount != null && !d.decision_rejects && ` · ${fmtUah(d.decision_amount)}`}
                </div>
                <div className="whitespace-pre-line">{d.resolution}</div>
                {(d.customer_accepted_at || d.carrier_accepted_at) && (
                  <div className="mt-1 text-[12px] text-quiet">
                    Прийняли: {[d.customer_accepted_at && "замовник", d.carrier_accepted_at && "перевізник"].filter(Boolean).join(", ")}
                  </div>
                )}
                {d.objected_at && (
                  <div className="mt-1 text-[12px] text-red-800">Не прийняв {d.objected_company}: {d.objection_text}</div>
                )}
              </div>
            )}
            <div className="text-[12px] text-quiet"><Stage d={d} /></div>
            {canWrite && <DisputeActions d={d} onDone={onDone} />}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Позначка «Інцидент» (ДТП, поломка): час прибуття призупинено; диспетчер перевізника знімає її. */
export function IncidentBanner({ t, onDone }: { t: TripDetail; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [eta, setEta] = useState("");
  if (!t.incident) return null;
  return (
    <div role="alert" className="border-b border-red-300 bg-red-50 px-4 py-2 text-red-900">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">Інцидент з {fmtDateTime(t.incident.since)}</span>
        <span>{t.incident.note}</span>
        <span className="text-[12px]">Час прибуття не рахується, доки диспетчер перевізника не зніме позначку.</span>
        {t.can_clear_incident && !open && (
          <button className="btn-secondary ml-auto" onClick={() => setOpen(true)}>Рейс продовжується</button>
        )}
      </div>
      {open && (
        <form
          className="mt-2 flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            run(`trips/${t.id}/incident/clear`, { note, eta });
          }}
        >
          <label className="flex flex-col gap-0.5">
            <span className="label">Що вирішили</span>
            <input className="field w-64" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Напр. колесо замінено, їде далі" />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="label">Новий час прибуття (необов’язково)</span>
            <input type="datetime-local" className="field" value={eta} onChange={(e) => setEta(e.target.value)} />
          </label>
          <button className="btn" disabled={busy}>Зняти позначку</button>
          <button type="button" className="btn-secondary" onClick={() => setOpen(false)}>Скасувати</button>
          {error && <p className="w-full text-[12px] text-red-700">{error}</p>}
        </form>
      )}
    </div>
  );
}
