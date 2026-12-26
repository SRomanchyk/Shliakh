"use client";

import { useSession } from "@/lib/session";

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[180px_1fr] gap-3 py-1">
      <dt className="label pt-px">{label}</dt>
      <dd>{value || <span className="text-quiet">—</span>}</dd>
    </div>
  );
}

const LEVEL_STYLE = ["bg-neutral-200 text-neutral-700", "bg-amber-100 text-amber-900", "bg-teal-light text-teal-dark", "bg-teal text-white"];

/** Огляд: профіль компанії (С-1). */
export default function OverviewView() {
  const { company, membership } = useSession();

  return (
    <>
      <div className="control-panel">
        <h1 className="text-[15px] font-semibold">{company.title}</h1>
        <span className={`badge ${LEVEL_STYLE[company.accreditation] ?? LEVEL_STYLE[0]}`}>{company.accreditation_display}</span>
        <span className="text-[12px] text-quiet">ролі: {company.roles.join(", ")}</span>
      </div>

      <div className="grid gap-4 p-4 lg:grid-cols-2">
        <section className="sheet">
          <h2 className="mb-2 text-[13px] font-semibold text-plum">Реквізити</h2>
          <dl>
            <Row label="Назва" value={company.title} />
            <Row label={company.code.length === 10 ? "РНОКПП" : "Код ЄДРПОУ"} value={company.code} />
            <Row label="Платник ПДВ" value={company.is_vat_payer ? `так, ІПН ${company.vat_number}` : "ні"} />
            <Row label="Юридична адреса" value={company.legal_address} />
            <Row label="Телефон" value={company.phone} />
            <Row label="E-mail" value={company.email} />
          </dl>
        </section>

        <section className="sheet">
          <h2 className="mb-2 text-[13px] font-semibold text-plum">Банк і доступ</h2>
          <dl>
            <Row label="Рахунок IBAN" value={<span className="tabular-nums">{company.iban}</span>} />
            <Row label="Банк" value={company.bank_name} />
            <Row label="Ваша посада" value={membership.position_display} />
            <Row label="Адміністратор компанії" value={membership.is_admin ? "так" : "ні"} />
          </dl>
          <p className="mt-3 text-[12px] text-quiet">
            Змінити реквізити й запросити колег можна буде тут; поки це робить оператор платформи.
          </p>
        </section>
      </div>
    </>
  );
}
