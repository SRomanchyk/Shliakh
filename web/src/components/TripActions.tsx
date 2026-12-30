"use client";

import { useState } from "react";
import { SiteReportButtons, siteKinds } from "@/components/SiteReports";
import { fmtDateTime, fmtNum } from "@/lib/format";
import { ROLE_HINTS, useAccess } from "@/lib/session";
import { useAction } from "@/lib/useAction";
import type { TripDetail } from "@/lib/types";

const ROLE_LABELS: Record<string, string> = {
  customer: "Замовник",
  carrier: "Перевізник",
  shipper: "Вантажовідправник",
  consignee: "Вантажоодержувач",
};

/** В-3 / О-3. Що може зробити з рейсом саме ця сторона: відвантаження, приймання, підпис е-ТТН, спір (ОП-3). */
export default function TripActions({ t, onDone }: { t: TripDetail; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const { canWrite, writeHint: blockedHint, can, seesMoney } = useAccess();
  // Кроки рейсу, приймання й спір — керівник, логіст, диспетчер (docs/roles-draft.md); бухгалтер — лише перегляд
  const writeHint = blockedHint ?? (can("trips") ? null : ROLE_HINTS.trips);
  const [weight, setWeight] = useState("");
  const [ticket, setTicket] = useState("");
  const [damage, setDamage] = useState("");
  const [disputeOpen, setDisputeOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [description, setDescription] = useState("");
  const [disputeRole, setDisputeRole] = useState<string>(t.my_roles[0] ?? "");
  const [claim, setClaim] = useState("");
  const [files, setFiles] = useState<FileList | null>(null);
  const roles = new Set(t.my_roles);
  const atLoading = roles.has("shipper") || roles.has("carrier");
  const atUnloading = roles.has("consignee") || roles.has("carrier");
  const step = (name: string, body: object = {}) => run(`trips/${t.id}/step/${name}`, body);

  const shortage = t.status === "unloading" && t.loaded_t && Number(weight.replace(",", ".")) > 0
    ? t.loaded_t - Number(weight.replace(",", "."))
    : null;
  const overNorm = shortage != null && t.loaded_t != null && shortage > t.loaded_t * 0.005;

  const items: React.ReactNode[] = [];

  if (t.status === "planned" && atLoading) {
    items.push(<button key="al" className="btn w-full justify-center" disabled={busy} onClick={() => step("arrive_loading")}>Машина прибула на завантаження</button>);
  }
  if (t.status === "in_transit" && atUnloading) {
    items.push(<button key="au" className="btn w-full justify-center" disabled={busy} onClick={() => step("arrive_unloading")}>Машина прибула на вивантаження</button>);
  }
  if ((t.status === "loading" && atLoading) || (t.status === "unloading" && atUnloading)) {
    const loading = t.status === "loading";
    items.push(
      <form
        key="w"
        className="flex flex-col gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          step(loading ? "load" : "deliver", loading ? { weight, ticket } : { weight, ticket, damage_note: damage });
        }}
      >
        <div className="text-[12px] font-semibold">{loading ? "Відвантаження за талоном зважування" : "Приймання за талоном зважування"}</div>
        <div className="grid grid-cols-2 gap-2">
          <label className="flex flex-col gap-0.5">
            <span className="label">Вага нетто, т</span>
            <input className="field text-right" inputMode="decimal" required placeholder={fmtNum(loading ? t.planned_t : t.loaded_t, 3)} value={weight} onChange={(e) => setWeight(e.target.value)} />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="label">№ талону</span>
            <input className="field" value={ticket} onChange={(e) => setTicket(e.target.value)} />
          </label>
        </div>
        {shortage != null && (
          <div className={`text-[12px] ${overNorm ? "font-semibold text-red-700" : "text-quiet"}`}>
            {shortage > 0 ? `Недостача ${fmtNum(shortage, 3)} т${overNorm ? " — понад норму 0,5 %" : " — у межах норми"}` : "Без недостачі"}
          </div>
        )}
        {!loading && (
          <label className="flex flex-col gap-0.5">
            <span className="label">Акт: пошкодження, зауваження (якщо є)</span>
            <textarea className="field h-14 py-1" value={damage} onChange={(e) => setDamage(e.target.value)} placeholder="Напр. пломба №2 пошкоджена" />
          </label>
        )}
        <button className="btn justify-center" disabled={busy}>{loading ? "Завантажено" : "Прийняти вантаж"}</button>
      </form>,
    );
  }
  if (roles.has("shipper") && !t.signed_shipper_at && ["in_transit", "unloading", "delivered"].includes(t.status)) {
    items.push(<button key="ss" className="btn-secondary w-full justify-center" disabled={busy} onClick={() => step("sign")}>Підписати е-ТТН як відправник</button>);
  }
  if (roles.has("consignee") && t.status === "delivered" && !t.signed_consignee_at) {
    items.push(<button key="sc" className="btn-secondary w-full justify-center" disabled={busy} onClick={() => step("sign")}>Підписати е-ТТН і акт приймання</button>);
  }

  // Склад на своїй точці: невідповідна машина, затримка відвантаження, відмова в прийманні (хвиля Д-1)
  if (siteKinds(t).length) {
    items.push(<SiteReportButtons key="site" t={t} onDone={onDone} />);
  }

  if (t.can_open_dispute) {
    items.push(
      disputeOpen ? (
        <form
          key="dispute"
          className="flex flex-col gap-2 border-t border-line pt-3"
          onSubmit={(e) => {
            e.preventDefault();
            // FormData: разом із текстом ідуть файли-докази (фото, скани)
            const body = new FormData();
            body.append("reason", reason);
            body.append("description", description);
            body.append("role", disputeRole);
            if (claim.trim()) body.append("claim_amount", claim.trim());
            Array.from(files ?? []).forEach((f) => body.append("files", f));
            run(`trips/${t.id}/dispute`, body).then((ok) => ok && setDisputeOpen(false));
          }}
        >
          <div className="text-[12px] font-semibold text-red-800">Відкрити спір</div>
          {t.my_roles.length > 1 && (
            <label className="flex flex-col gap-0.5">
              <span className="label">Від імені</span>
              <select className="field" value={disputeRole} onChange={(e) => setDisputeRole(e.target.value)}>
                {t.my_roles.map((r) => <option key={r} value={r}>{ROLE_LABELS[r] ?? r}</option>)}
              </select>
            </label>
          )}
          <label className="flex flex-col gap-0.5">
            <span className="label">Причина</span>
            <select className="field" required value={reason} onChange={(e) => setReason(e.target.value)}>
              <option value="">— оберіть —</option>
              {t.dispute_reasons.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
            </select>
          </label>
          {t.shortage_dispute && (
            <p className={`text-[11px] ${t.shortage_dispute.expired ? "text-red-800" : "text-quiet"}`}>
              {t.shortage_dispute.expired
                ? `Строк спору про недостачу минув ${fmtDateTime(t.shortage_dispute.until)} (${t.shortage_dispute.hours} год після приймання): вага на вивантаженні вважається погодженою. Інші причини — доступні.`
                : `Спір про недостачу можна відкрити до ${fmtDateTime(t.shortage_dispute.until)} — ${t.shortage_dispute.hours} год після приймання вантажу.`}
            </p>
          )}
          <label className="flex flex-col gap-0.5">
            <span className="label">Що сталося</span>
            <textarea className="field h-16 py-1" required minLength={5} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Напр. недостача 0,4 т понад норму, талон В-0006" />
          </label>
          {seesMoney && (
            <label className="flex flex-col gap-0.5">
              <span className="label">Сума вимоги, грн{reason === "idle" || reason === "shortage" ? " (порожньо — порахує система)" : " (якщо є)"}</span>
              <input className="field text-right" inputMode="decimal" value={claim} onChange={(e) => setClaim(e.target.value)} placeholder="напр. 1900" />
            </label>
          )}
          <label className="flex flex-col gap-0.5">
            <span className="label">Докази: фото, скани, до 10 файлів</span>
            <input type="file" multiple accept="image/*,.pdf,.doc,.docx,.xls,.xlsx,.txt" onChange={(e) => setFiles(e.target.files)} />
          </label>
          <p className="text-[11px] text-quiet">
            Рейс не зупиняється. Друга сторона договору має відповісти протягом 3 діб, інакше спір перейде до оператора.
            На час спору заморожується лише сума вимоги.
          </p>
          <div className="flex gap-2">
            <button className="btn justify-center" disabled={busy}>Відкрити спір</button>
            <button type="button" className="btn-secondary justify-center" onClick={() => setDisputeOpen(false)}>Скасувати</button>
          </div>
        </form>
      ) : (
        <button key="dispute" className="btn-secondary w-full justify-center" onClick={() => setDisputeOpen(true)}>Відкрити спір</button>
      ),
    );
  }

  if (items.length === 0) return null;
  if (!canWrite || writeHint) {
    return (
      <section className="sheet">
        <h2 className="mb-1 text-[13px] font-semibold text-plum">Дії</h2>
        <p className="text-[12px] text-quiet">{writeHint}.</p>
      </section>
    );
  }
  return (
    <section className="sheet border-teal">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Дії</h2>
      <div className="flex flex-col gap-3">{items}</div>
      {error && <p role="alert" className="mt-2 text-[12px] text-red-700">{error}</p>}
      <p className="mt-2 text-[11px] text-quiet">Підпис — імітація; справжній через Вчасно ЕДО після договору.</p>
    </section>
  );
}
