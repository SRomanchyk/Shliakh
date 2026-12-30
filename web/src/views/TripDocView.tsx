"use client";

import { useParams } from "next/navigation";
import DocSheet, { DocTable, Signatures } from "@/components/DocSheet";
import TtnForm from "@/components/TtnForm";
import { fmtHours, fmtMinutes, tripIdleTerms } from "@/components/IdleTime";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import type { IdlePoint, TripDetail } from "@/lib/types";

/** Простій на точці для документа: «на точці 4 год 35 хв, понад норму 1,5 год — 525 грн». */
function idleText(p: IdlePoint): string {
  if (p.over_hours == null) return "";
  const sum = p.amount ? ` — ${fmtUah(p.amount)}` : "";
  return `на точці ${fmtMinutes(p.stay_min)}, понад норму ${p.over_hours ? fmtHours(p.over_hours) : "немає"}${sum}`;
}

const co = (c: { name: string; code: string; address: string }) => `${c.name}, код ${c.code}, ${c.address}`;

/** Друковані документи рейсу: ТТН і акт приймання-передачі вантажу. */
export default function TripDocView({ doc }: { doc: "ttn" | "act" }) {
  const { id } = useParams<{ id: string }>();
  const { data: t, error, loading } = useApi<TripDetail>(`trips/${id}`);
  if (!t) return <Loading error={error} loading={loading} />;
  const ttn = t.ttn;
  const idle = t.idle;
  const back = { href: `/cabinet/trips/${t.id}`, label: `рейс ${t.ttn_number}` };

  if (doc === "ttn") {
    // форма № 1-ТН за зразком ТТН-2026.xlsx (components/TtnForm.tsx)
    return (
      <DocSheet back={back}>
        <TtnForm t={t} />
      </DocSheet>
    );
  }

  const shortage = t.shortage_t;
  const norm = t.loaded_t != null ? t.loaded_t * 0.005 : null;
  return (
    <DocSheet back={back}>
      <h1 className="text-center text-[16px] font-bold">АКТ ПРИЙМАННЯ-ПЕРЕДАЧІ ВАНТАЖУ</h1>
      <p className="mb-4 text-center">до ТТН № {ttn.number} від {fmtDate(ttn.date)}</p>
      <p className="mb-3">
        Вантажоодержувач {co(ttn.consignee)} прийняв від перевізника {co(ttn.carrier)} (водій {ttn.driver.name},
        {" "}{ttn.vehicle.tractor}, причіп {ttn.vehicle.trailer}) вантаж за договором замовника {ttn.customer.name}:
      </p>
      <DocTable rows={[
        ["Вантаж", ttn.cargo.name],
        ["Пункт розвантаження", ttn.unloading_point],
        ["Прибуття на вивантаження", fmtDateTime(t.arrived_unloading_at, true)],
        ["Дата й час приймання", fmtDateTime(t.delivered_at, true)],
        ["Простій на вивантаженні", idleText(idle.unloading)],
        ["Простій на завантаженні", idleText(idle.loading)],
        ["Вага на завантаженні", t.loaded_t != null ? `${fmtNum(t.loaded_t, 3)} т (талон ${t.loading_ticket || "—"})` : ""],
        ["Вага на вивантаженні", t.unloaded_t != null ? `${fmtNum(t.unloaded_t, 3)} т (талон ${t.unloading_ticket || "—"})` : ""],
        ["Недостача", shortage != null ? `${fmtNum(Math.max(shortage, 0), 3)} т` : ""],
        ["Норма природної втрати (0,5 %)", norm != null ? `${fmtNum(norm, 3)} т` : ""],
        ["Висновок", shortage == null ? "вантаж ще не прийнято" : shortage > (norm ?? 0) ? "недостача понад норму" : "у межах норми"],
        ["Пошкодження, зауваження", t.damage_note || "немає"],
      ]} />
      {t.status !== "delivered" && <p className="mt-3 font-semibold text-red-700 print:text-black">Вантаж ще не прийнято: акт заповниться після приймання.</p>}
      <Signatures parties={[
        { role: "Вантажоодержувач", name: ttn.consignee.name, signedAt: t.signed_consignee_at },
        { role: "Водій перевізника", name: ttn.driver.name, signedAt: t.signed_driver_at },
      ]} />
    </DocSheet>
  );
}
