"use client";

import { useParams } from "next/navigation";
import DocSheet, { DocTable, Signatures } from "@/components/DocSheet";
import { TtnMarks } from "@/components/TripChanges";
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
    return (
      <DocSheet back={back}>
        <div className="flex items-start justify-between">
          <div className="text-[10px] text-neutral-600">Сформовано на платформі «Шлях»<br />{t.ttn_fixed ? "дані зафіксовано при виїзді" : "чернетка з поточних даних"}</div>
          <div className="text-right text-[10px] text-neutral-600">Е-ТТН через Вчасно ЕДО —<br />після підключення інтеграції</div>
        </div>
        <h1 className="mt-4 text-center text-[16px] font-bold">ТОВАРНО-ТРАНСПОРТНА НАКЛАДНА № {ttn.number}</h1>
        <p className="mb-4 text-center">від {fmtDate(ttn.date)}</p>
        <DocTable rows={[
          ["Автомобіль (тягач)", ttn.vehicle.tractor],
          ["Причіп / напівпричіп", ttn.vehicle.trailer],
          ["Вид перевезень", ttn.vehicle.transport_kind],
          ["Автомобільний перевізник", co(ttn.carrier)],
          // Номер посвідчення — як вимагає форма ТТН; у чернетці (до завантаження) його бачить лише перевізник
          ["Водій", ttn.driver.license ? `${ttn.driver.name}, посвідчення ${ttn.driver.license}` : ttn.driver.name],
          ["Замовник", co(ttn.customer)],
          ["Вантажовідправник", co(ttn.shipper)],
          ["Вантажоодержувач", co(ttn.consignee)],
          ["Пункт навантаження", ttn.loading_point],
          // години вікна завантаження замовлення (хвиля 4); у старих ТТН їх немає
          ...(ttn.loading_hours ? [["Час завантаження", `${fmtDate(ttn.date)}, ${ttn.loading_hours}`] as [string, string]] : []),
          ["Пункт розвантаження", ttn.unloading_point],
          ["Страхування вантажу", t.insurance.insured
            ? `Застраховано${t.insurance.insured_sum != null ? ` на ${fmtUah(t.insurance.insured_sum)}` : ""}: ${t.insurance.insurer}, поліс № ${t.insurance.policy_number}`
            : "не застраховано"],
        ]} />
        <h2 className="mt-5 mb-1 font-bold">Відомості про вантаж</h2>
        <table className="w-full border-collapse text-center">
          <thead>
            <tr className="bg-neutral-50">
              {["Найменування", "Од.", "Кількість", "Ціна з ПДВ, грн", "Сума з ПДВ, грн", "Пакування", "Супровідні документи"].map((h) => (
                <th key={h} className="border border-neutral-400 px-1 py-1 font-semibold">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td className="border border-neutral-400 px-1 py-1 text-left">{ttn.cargo.name}</td>
              <td className="border border-neutral-400 px-1 py-1">{ttn.cargo.unit}</td>
              <td className="border border-neutral-400 px-1 py-1">{ttn.cargo.quantity}</td>
              <td className="border border-neutral-400 px-1 py-1">{ttn.cargo.price_per_t || "—"}</td>
              <td className="border border-neutral-400 px-1 py-1">{ttn.cargo.sum || "—"}</td>
              <td className="border border-neutral-400 px-1 py-1">{ttn.cargo.packaging}</td>
              <td className="border border-neutral-400 px-1 py-1 text-left">{ttn.cargo.accompanying_docs || "—"}</td>
            </tr>
          </tbody>
        </table>
        <h2 className="mt-5 mb-1 font-bold">Вантажно-розвантажувальні операції</h2>
        <DocTable rows={[
          ["Прибуття на завантаження", fmtDateTime(t.arrived_loading_at, true)],
          ["Вибуття із завантаження", fmtDateTime(t.departed_loading_at, true)],
          ["Простій на завантаженні", idleText(idle.loading)],
          ["Вага на завантаженні (талон)", t.loaded_t != null ? `${fmtNum(t.loaded_t, 3)} т${t.loading_ticket ? `, талон ${t.loading_ticket}` : ""}` : ""],
          ["Прибуття на вивантаження", fmtDateTime(t.arrived_unloading_at, true)],
          ["Вивантажено", fmtDateTime(t.delivered_at, true)],
          ["Простій на вивантаженні", idleText(idle.unloading)],
          ["Вага на вивантаженні (талон)", t.unloaded_t != null ? `${fmtNum(t.unloaded_t, 3)} т${t.unloading_ticket ? `, талон ${t.unloading_ticket}` : ""}` : ""],
          ["Умова простою", tripIdleTerms(idle)],
        ]} />
        <TtnMarks tripId={t.id} print />
        <Signatures parties={[
          { role: "Вантажовідправник", name: ttn.shipper.name, signedAt: t.signed_shipper_at },
          { role: "Водій (прийняв вантаж)", name: ttn.driver.name, signedAt: t.signed_driver_at },
          { role: "Вантажоодержувач", name: ttn.consignee.name, signedAt: t.signed_consignee_at },
        ]} />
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
