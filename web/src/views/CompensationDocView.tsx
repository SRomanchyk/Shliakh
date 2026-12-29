"use client";

import { useParams } from "next/navigation";
import DocSheet, { DocTable, Signatures } from "@/components/DocSheet";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum, fmtUah } from "@/lib/format";

type Party = { title: string; code: string; address: string; iban: string; bank: string; email: string; phone: string };
type Doc = {
  id: number; number: string; kind: "shortage" | "damage" | "idle"; kind_display: string;
  state: string; state_display: string; payer: string; payer_display: string;
  customer: Party; carrier: Party;
  trip: {
    id: number; ttn_number: string; date: string; order_id: number; order_number: number; cargo_name: string;
    route: string; tractor: string; trailer: string; driver: string; delivered_at: string | null; damage_note: string;
  };
  contract_number: string;
  freight_invoice: { number: string; date: string } | null;
  dispute: {
    reason_display: string; description: string; opened_company: string; opened_role_display: string; created_at: string;
    state_display: string; response_due_at: string | null; response: string; response_display: string; response_text: string;
    responded_at: string | null; resolution: string; decided_at: string | null; settled_by_parties: boolean; attachments: string[];
  };
  calc: Record<string, string>;
  claimed_amount: number | null; amount: number | null; limit_amount: number | null;
  method: string; method_display: string; freight_amount: number | null; withheld_amount: number; separate_amount: number;
  invoiced_idle: number | null; claim_at: string | null; settlement_at: string | null; settlement_due_at: string | null;
  customer_signed_at: string | null; carrier_signed_at: string | null; accepted_by_silence: boolean;
};

const t3 = (v?: string) => (v ? `${fmtNum(Number(v), 3)} т` : "");
const pct = (v?: string) => (v ? `${fmtNum(Number(v), 3)} %` : "");

function PartyBlock({ role, p }: { role: string; p: Party }) {
  return (
    <div>
      <div className="font-semibold">{role}</div>
      <div>{p.title}</div>
      <div>Код: {p.code}</div>
      <div>{p.address}</div>
      {p.iban && <div>IBAN {p.iban}{p.bank && `, ${p.bank}`}</div>}
    </div>
  );
}

/** Розрахунок недостачі за формулою 4.2 (знімок даних рейсу). */
function ShortageCalc({ c }: { c: Record<string, string> }) {
  return (
    <DocTable rows={[
      ["Вага на завантаженні (нетто)", `${t3(c.loaded_t)}${c.loading_ticket ? `, талон № ${c.loading_ticket}` : ""}`],
      ["Вага на вивантаженні (нетто)", `${t3(c.unloaded_t)}${c.unloading_ticket ? `, талон № ${c.unloading_ticket}` : ""}`],
      ["Недостача", t3(c.shortage_t)],
      ["Допуск: норма убутку + похибка ваг", `${pct(c.norm_percent)} + ${pct(c.scale_percent)} від ваги завантаження = ${t3(c.tolerance_t)}`],
      ["Недостача понад норму", t3(c.over_t)],
      ["Ціна вантажу з договору", c.price_per_t ? `${fmtUah(Number(c.price_per_t))} за т з ПДВ` : "не вказано"],
      ["Компенсація за розрахунком", c.amount ? fmtUah(Number(c.amount)) : "—"],
    ]} />
  );
}

/** Претензія, акт врегулювання або коригування простою — з даних рейсу й спору (задача 2.7). */
export default function CompensationDocView() {
  const { id, cid, doc } = useParams<{ id: string; cid: string; doc: string }>();
  const { data: d, error, loading } = useApi<Doc>(`compensations/${cid}`);
  if (!d) return <Loading error={error} loading={loading} />;
  const back = { href: `/cabinet/trips/${id}`, label: `рейс ТТН ${d.trip.ttn_number}` };
  const tripRows: [string, React.ReactNode][] = [
    ["Рейс (ТТН)", `№ ${d.trip.ttn_number} від ${fmtDate(d.trip.date)}`],
    ["Договір-заявка", d.contract_number ? `№ ${d.contract_number}` : ""],
    ["Замовлення на платформі", `№${d.trip.order_number}`],
    ["Вантаж і маршрут", `${d.trip.cargo_name}; ${d.trip.route}`],
    ["Транспорт і водій", [d.trip.tractor, d.trip.trailer, d.trip.driver].filter(Boolean).join(", ")],
    ["Доставлено", d.trip.delivered_at ? fmtDateTime(d.trip.delivered_at) : ""],
  ];

  if (doc === "claim") {
    return (
      <DocSheet back={back}>
        <h1 className="text-center text-[16px] font-bold">ПРЕТЕНЗІЯ № {d.number}</h1>
        <p className="mb-4 text-center">щодо {d.kind === "shortage" ? "недостачі вантажу" : "пошкодження вантажу"} від {d.claim_at ? fmtDate(d.claim_at.slice(0, 10)) : ""}</p>
        <div className="mb-4 grid grid-cols-2 gap-6">
          <PartyBlock role="Заявник (замовник)" p={d.customer} />
          <PartyBlock role="Кому (перевізник)" p={d.carrier} />
        </div>
        <DocTable rows={tripRows} />
        <h2 className="mb-1 mt-4 font-semibold">Обставини</h2>
        <p className="whitespace-pre-line">{d.dispute.description}</p>
        {d.trip.damage_note && <p className="mt-1">Зауваження в акті приймання: {d.trip.damage_note}</p>}
        {d.dispute.attachments.length > 0 && <p className="mt-1">Докази: {d.dispute.attachments.join(", ")}.</p>}
        <h2 className="mb-1 mt-4 font-semibold">Розрахунок</h2>
        {d.kind === "shortage" ? <ShortageCalc c={d.calc} /> : (
          <DocTable rows={[
            ["Сума збитку", "за актом пошкоджень, лабораторним аналізом чи іншими доказами, доданими до спору"],
            ["Вартість вантажу рейсу (межа)", d.calc.cargo_value ? fmtUah(Number(d.calc.cargo_value)) : "ціну вантажу не вказано"],
          ]} />
        )}
        <p className="mt-4">
          Вимагаємо відшкодувати <b>{fmtUah(d.claimed_amount ?? 0)}</b>
          {d.kind === "shortage" ? " — вартість вантажу, втраченого понад норму природного убутку." : " — вартість втрати якості чи ушкодження вантажу."}
          {" "}Відповідь просимо надати на платформі «Шлях» до {d.dispute.response_due_at ? fmtDateTime(d.dispute.response_due_at, true) : "строку, визначеного правилами"}.
        </p>
        {d.dispute.response && (
          <p className="mt-2 rounded border border-neutral-300 p-2">
            Відповідь перевізника ({d.dispute.responded_at ? fmtDateTime(d.dispute.responded_at) : ""}): {d.dispute.response_display}
            {d.dispute.response_text && ` — ${d.dispute.response_text}`}
          </p>
        )}
        <Signatures parties={[{ role: "Замовник", name: d.customer.title, signedAt: d.claim_at }]} />
        <p className="mt-3 text-[10px] text-neutral-600">Стан на платформі: {d.state_display}. Юридичний текст претензії — після погодження з юристом.</p>
      </DocSheet>
    );
  }

  const idle = d.kind === "idle";
  const basis = d.dispute.settled_by_parties
    ? `сторони погодили вимогу у спорі «${d.dispute.reason_display}» (${d.dispute.responded_at ? fmtDate(d.dispute.responded_at.slice(0, 10)) : ""})`
    : `рекомендаційне рішення оператора платформи від ${d.dispute.decided_at ? fmtDate(d.dispute.decided_at.slice(0, 10)) : ""}, прийняте сторонами`;
  return (
    <DocSheet back={back}>
      <h1 className="text-center text-[16px] font-bold">
        {idle ? `КОРИГУВАННЯ ПРОСТОЮ № ${d.number}` : `АКТ ВРЕГУЛЮВАННЯ СПОРУ № ${d.number}`}
      </h1>
      <p className="mb-4 text-center">
        {idle && d.freight_invoice ? `до рахунку на фрахт № ${d.freight_invoice.number} від ${fmtDate(d.freight_invoice.date)}, ` : ""}
        від {d.settlement_at ? fmtDate(d.settlement_at.slice(0, 10)) : ""}
      </p>
      <div className="mb-4 grid grid-cols-2 gap-6">
        <PartyBlock role="Замовник" p={d.customer} />
        <PartyBlock role="Перевізник" p={d.carrier} />
      </div>
      <DocTable rows={tripRows} />
      <h2 className="mb-1 mt-4 font-semibold">Підстава</h2>
      <p>{basis}.{d.dispute.resolution && ` Рішення: ${d.dispute.resolution}`}</p>
      {d.kind === "shortage" && <div className="mt-2"><ShortageCalc c={d.calc} /></div>}
      <h2 className="mb-1 mt-4 font-semibold">Сторони домовилися</h2>
      {idle ? (
        <DocTable rows={[
          ["Простій у рахунку на фрахт", fmtUah(d.invoiced_idle ?? 0)],
          ["Коригування", `${d.payer === "customer" ? "+" : "−"}${fmtUah(d.amount ?? 0)} (${d.payer === "customer" ? "доплачує замовник" : "зменшення суми простою"})`],
          ["Простій після коригування", fmtUah(Number(d.invoiced_idle ?? 0) + (d.payer === "customer" ? 1 : -1) * Number(d.amount ?? 0))],
          ["Рахунок на фрахт", "не змінюється; це коригування — доповнення до нього"],
        ]} />
      ) : (
        <DocTable rows={[
          ["Сума компенсації", fmtUah(d.amount ?? 0)],
          ...(d.calc.limited_from ? [["Обмеження", `вимогу ${fmtUah(Number(d.calc.limited_from))} обмежено вартістю втраченого чи ушкодженого вантажу`] as [string, string]] : []),
          ["Спосіб", d.method_display],
          ["Фрахт рейсу", d.freight_amount != null ? fmtUah(d.freight_amount) : ""],
          ["Утримується з фрахту", fmtUah(d.withheld_amount)],
          ["До виплати перевізнику", d.freight_amount != null ? fmtUah(Number(d.freight_amount) - Number(d.withheld_amount)) : ""],
          ["Окремою вимогою", Number(d.separate_amount) > 0 ? fmtUah(d.separate_amount) : "—"],
          ["Плата платформи", "не повертається (послугу платформи надано)"],
        ]} />
      )}
      <p className="mt-4 rounded border border-dashed border-neutral-400 p-2 text-[11px] text-neutral-700">
        Рахунки на фрахт і на послуги платформи не змінюються. Утримання з фрахту відображається на платформі; рух коштів —
        після підключення банку. Чи є компенсація об’єктом ПДВ і чи потрібне коригування податкової накладної — вирішує бухгалтер сторони.
      </p>
      <Signatures parties={[
        { role: "Замовник", name: d.customer.title, signedAt: d.customer_signed_at ?? (d.accepted_by_silence ? true : null) },
        { role: "Перевізник", name: d.carrier.title, signedAt: d.carrier_signed_at ?? (d.accepted_by_silence ? true : null) },
      ]} />
      <p className="mt-3 text-[10px] text-neutral-600">
        Стан на платформі: {d.state_display}.
        {d.state === "settlement" && d.settlement_due_at && ` Підписати до ${fmtDateTime(d.settlement_due_at, true)}.`}
        {d.accepted_by_silence && " Прийнято мовчанням після рішення оператора."}
      </p>
    </DocSheet>
  );
}
