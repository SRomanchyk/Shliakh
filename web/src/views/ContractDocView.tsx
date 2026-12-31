"use client";

import { useParams } from "next/navigation";
import ContractNegotiation from "@/components/ContractNegotiation";
import DocSheet, { DocTable, Signatures } from "@/components/DocSheet";
import { idleTerms } from "@/components/IdleTime";
import { cancelTerms } from "@/components/TripChanges";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum, fmtUah } from "@/lib/format";
import type { Order } from "@/lib/types";

/** Умови договору (узгодження, хвиля 5): погоджені сторонами або з замовлення. Ставки простою — null без права «суми». */
type ContractTerms = {
  date_from: string; date_to: string; period_display: string;
  loading_free_hours: number; loading_idle_rate: number | null;
  unloading_free_hours: number; unloading_idle_rate: number | null;
  loss_norm_percent: number; cargo_price_per_t: number | null;
  payment_days: number | null; special_terms: string;
};
type Party = { title: string; code: string; address: string; iban: string; bank: string; vat: string; phone: string; email: string };
type Contract = {
  number: string; created_at: string; status: string; status_display: string; signed_at: string | null;
  customer: Party; carrier: Party; order: Order; trips: number; volume_t: number;
  /** null — посада не бачить сум (диспетчер, docs/roles-draft.md). */
  rate: number | null;
  rate_unit_display: string; amount: number | null;
  // узгодження договору (хвиля 5): чинна редакція, непогоджена пропозиція, умови договору
  revision: { number: number; at: string }; pending_revision: number | null; terms: ContractTerms;
};

function PartyBlock({ role, p }: { role: string; p: Party }) {
  return (
    <div>
      <div className="font-semibold">{role}</div>
      <div>{p.title}</div>
      <div>Код: {p.code}{p.vat && `, ІПН ${p.vat}`}</div>
      <div>{p.address}</div>
      <div>IBAN {p.iban}{p.bank && `, ${p.bank}`}</div>
      {(p.phone || p.email) && <div>{[p.phone, p.email].filter(Boolean).join(", ")}</div>}
    </div>
  );
}

/** Договір-заявка на перевезення частини замовлення (дані угоди; юридичний текст — від юриста). */

const HIDDEN = "приховано: суми бачать керівник, логіст і бухгалтер";
export default function ContractDocView() {
  const { id, alloc } = useParams<{ id: string; alloc: string }>();
  const { data: c, error, loading, reload } = useApi<Contract>(`allocations/${alloc}/contract`);
  if (!c) return <Loading error={error} loading={loading} />;
  const o = c.order;
  const unit = o.rate_unit === "per_t" ? "грн/т" : "грн/рейс";
  const t = c.terms;

  return (
    <DocSheet back={{ href: `/cabinet/orders/${id}`, label: `замовлення №${o.number}` }}>
      <h1 className="text-center text-[16px] font-bold">ДОГОВІР-ЗАЯВКА № {c.number}</h1>
      <p className="mb-1 text-center">на перевезення вантажу автомобільним транспортом</p>
      <p className="mb-1 text-center">від {fmtDate(c.created_at.slice(0, 10))}</p>
      <p className="mb-4 text-center text-[11px]">
        редакція № {c.revision.number} від {fmtDate(String(c.revision.at).slice(0, 10))}
        {c.pending_revision != null && <span className="print:hidden"> · на узгодженні редакція № {c.pending_revision}</span>}
      </p>
      <div className="mb-4 grid grid-cols-2 gap-6">
        <PartyBlock role="Замовник" p={c.customer} />
        <PartyBlock role="Перевізник" p={c.carrier} />
      </div>
      <DocTable rows={[
        ["Замовлення на платформі", `№${o.number}`],
        ["Вантаж", `${o.cargo_name}${o.packaging ? `, ${o.packaging.toLowerCase()}` : ""}`],
        ["Вантажовідправник", o.shipper.title],
        ["Пункт навантаження", `${o.loading_point.name}, ${o.loading_point.address}`],
        ["Вантажоодержувач", o.consignee.title],
        ["Пункт розвантаження", `${o.unloading_point.name}, ${o.unloading_point.address}`],
        ["Відстань", o.distance_km ? `${o.distance_km} км` : ""],
        ["Період завантаження", t.period_display],
        ["Тип кузова", `${o.body_display}${o.temperature ? `, ${o.temperature}` : ""}`],
        ["Кількість рейсів", `${c.trips} по ${fmtNum(o.trip_t, 3)} т (разом ${fmtNum(c.volume_t, 3)} т)`],
        ["Ставка", c.rate == null ? HIDDEN : `${fmtNum(c.rate)} ${unit} (${c.rate_unit_display})`],
        ["Сума фрахту (план)", c.amount == null ? HIDDEN : fmtUah(c.amount)],
        ["Супровідні документи", o.accompanying_docs],
        ["Перевезення власним автопарком", "так, залучення субпідрядників заборонено правилами платформи"],
        ["Розрахунок за фактом", o.rate_unit === "per_t"
          ? `фрахт ${o.freight_weight_display} за талонами зважування (ТТН кожного рейсу)`
          : "за рейс; вага — за талонами зважування (ТТН кожного рейсу)"],
        // компенсації (задача 2.7): ціна вантажу, норма убутку — підстава розрахунку недостачі
        ["Ціна вантажу", t.cargo_price_per_t ? `${fmtUah(t.cargo_price_per_t)} за т з ПДВ` : ""],
        ["Недостача", `понад норму природного убутку ${fmtNum(t.loss_norm_percent, 3)} %`
          + (Number(o.scale_tolerance_percent) > 0 ? ` і похибку ваг ${fmtNum(o.scale_tolerance_percent, 3)} %` : "")
          + " від ваги на завантаженні компенсується перевізником за ціною вантажу (претензія й акт врегулювання на платформі)"],
        ["Простій на точках", idleTerms(t)],
        ["Скасування рейсу замовником", cancelTerms(o.idle_run_percent)],
        ["Облік простою", "час — з кроків рейсу (прибуття й виїзд, на вивантаженні — до приймання), понад норму "
          + "повними 15 хвилинами; оплата простою — окремими рядками (завантаження й вивантаження) у рахунку на фрахт, понад резерв оплати"],
        ["Строк оплати", t.payment_days != null
          ? `${t.payment_days} календарних днів після підпису акта одержувачем` : "за типовими умовами платформи"],
        ["Особливі умови", t.special_terms ? <span className="whitespace-pre-wrap">{t.special_terms}</span> : ""],
      ]} />
      <p className="mt-4 rounded border border-dashed border-neutral-400 p-2 text-[11px] text-neutral-700">
        Типові умови перевезення (відповідальність, страхування, форс-мажор) додаються з оферти
        платформи після погодження з юристом. Цей документ містить дані угоди, сформовані на платформі «Шлях».
      </p>
      <Signatures parties={[
        { role: "Замовник", name: c.customer.title, signedAt: c.status !== "draft" },
        { role: "Перевізник", name: c.carrier.title, signedAt: c.signed_at },
      ]} />
      <p className="mt-3 text-[10px] text-neutral-600">Стан на платформі: {c.status_display}.</p>
      <ContractNegotiation allocationId={alloc} onChanged={reload} />
    </DocSheet>
  );
}
