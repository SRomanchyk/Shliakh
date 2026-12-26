"use client";

import { useState } from "react";
import { fmtNum } from "@/lib/format";
import { useAction } from "@/lib/useAction";
import type { TripDetail } from "@/lib/types";

/** В-3 / О-3. Що може зробити з рейсом саме ця сторона: відвантаження, приймання, підпис е-ТТН. */
export default function TripActions({ t, onDone }: { t: TripDetail; onDone: () => void }) {
  const { run, busy, error } = useAction(onDone);
  const [weight, setWeight] = useState("");
  const [ticket, setTicket] = useState("");
  const [damage, setDamage] = useState("");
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

  if (items.length === 0) return null;
  return (
    <section className="sheet border-teal">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Дії</h2>
      <div className="flex flex-col gap-3">{items}</div>
      {error && <p role="alert" className="mt-2 text-[12px] text-red-700">{error}</p>}
      <p className="mt-2 text-[11px] text-quiet">Підпис — імітація; справжній через Вчасно ЕДО після договору.</p>
    </section>
  );
}
