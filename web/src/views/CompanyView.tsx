"use client";

import { useRef, useState } from "react";
import CompanyForm from "@/components/CompanyForm";
import CompanyTabs from "@/components/CompanyTabs"; // інтеграції
import { CustomerReviewsList } from "@/components/CustomerReviews";
import { CarrierReviewsList } from "@/components/Reviews";
import { Badge, ControlPanel, Empty, Field, Loading } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { CanDo, useSession } from "@/lib/session";
import type { Company } from "@/lib/types";

type Doc = {
  id: number;
  kind: string;
  kind_display: string;
  number: string;
  valid_to: string | null;
  expired: boolean;
  status: "pending" | "approved" | "rejected";
  status_display: string;
  review_note: string;
  uploaded_at: string;
  reviewed_at: string | null;
  file_name: string;
};
type Docs = { kinds: { value: string; label: string }[]; documents: Doc[] };

const LEVEL_HINT: Record<number, string> = {
  0: "Завантажте виписку з ЄДР — оператор звірить реквізити (рівень 1).",
  1: "Для рівня 2 потрібні перевірені документи: перевізнику — ліцензія й поліс страхування відповідальності.",
  2: "Рівень 3 — повна перевірка оператором (історія, суди, санкції).",
  3: "Найвищий рівень довіри на платформі.",
};

/** С-1: профіль компанії, рівень акредитації й документи на перевірку (ОП-1). */
export default function CompanyView() {
  const { company: sessionCompany, membership } = useSession();
  // Свіжі реквізити з сервера (після зміни сесія ще тримає старі)
  const fresh = useApi<Company>(`companies/${sessionCompany.id}`);
  const [saved, setSaved] = useState<Company | null>(null);
  const company = [saved, fresh.data].find((c) => c?.id === sessionCompany.id) ?? sessionCompany;
  const [editing, setEditing] = useState(false);
  const { data, error, loading, reload } = useApi<Docs>(`companies/${company.id}/documents`);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const formRef = useRef<HTMLFormElement>(null);

  async function upload(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setProblem(null);
    try {
      await api(`companies/${company.id}/documents`, { method: "POST", body: new FormData(e.currentTarget) });
      formRef.current?.reset();
      reload();
    } catch (err) {
      setProblem(err instanceof ApiError ? err.message : "Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <ControlPanel title={company.title}>
        <Badge code={company.accreditation ? "approved" : "pending"}>{company.accreditation_display}</Badge>
      </ControlPanel>
      <CompanyTabs active="profile" />{/* інтеграції: вкладка «Інтеграції» для адміністратора */}
      <div className="grid gap-3 p-3 sm:gap-4 sm:p-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
        <section className="sheet">
          <div className="mb-2 flex items-center">
            <h2 className="font-semibold">Реквізити</h2>
            <span className="ml-auto">
              <CanDo action="requisites">
                <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" onClick={() => setEditing(true)}>Змінити</button>
              </CanDo>
            </span>
          </div>
          <dl>
            <Field label="Повна назва">{company.title}</Field>
            <Field label="ЄДРПОУ / РНОКПП">{company.code}</Field>
            <Field label="Платник ПДВ">{company.is_vat_payer ? `так, ІПН ${company.vat_number}` : "ні"}</Field>
            <Field label="Юридична адреса">{company.legal_address}</Field>
            <Field label="Телефон">{company.phone}</Field>
            <Field label="E-mail">{company.email}</Field>
            <Field label="IBAN">{company.iban}</Field>
            <Field label="Банк">{company.bank_name}</Field>
            <Field label="Ролі">{company.roles.join(", ")}</Field>
            <Field label="Ваша посада">{membership.position_display}{membership.is_admin ? ", адміністратор" : ""}</Field>
          </dl>
          <p className="mt-3 text-[12px] text-quiet">
            Реквізити вносить сама компанія. Код ЄДРПОУ не змінюється; зміну назви оператор звіряє з ЄДР
            (згодом — автоматично через реєстр).
          </p>
        </section>

        <section className="sheet">
          <h2 className="mb-1 font-semibold">Акредитація й документи</h2>
          <p className="mb-3 text-[12px] text-quiet">{LEVEL_HINT[company.accreditation] ?? ""}</p>

          {!data ? (
            <Loading error={error} loading={loading} />
          ) : data.documents.length ? (
            <div className="overflow-x-auto">
            <table className="list min-w-[480px]">
              <thead>
                <tr>
                  <th>Документ</th>
                  <th>Діє до</th>
                  <th>Стан</th>
                  <th>Файл</th>
                </tr>
              </thead>
              <tbody>
                {data.documents.map((d) => (
                  <tr key={d.id}>
                    <td>
                      {d.kind_display}
                      {d.number && <div className="text-[12px] text-quiet">№ {d.number}</div>}
                    </td>
                    <td className="whitespace-nowrap">
                      {d.valid_to ? fmtDate(d.valid_to) : "—"}
                      {d.expired && <div><Badge code="expired">прострочено</Badge></div>}
                    </td>
                    <td>
                      <Badge code={d.status}>{d.status_display}</Badge>
                      <div className="text-[11px] text-quiet">{fmtDateTime(d.reviewed_at ?? d.uploaded_at)}</div>
                      {d.review_note && <div className="text-[12px] text-red-800">{d.review_note}</div>}
                    </td>
                    <td>
                      <a href={`/api/company-documents/${d.id}/file`} target="_blank" rel="noreferrer">{d.file_name}</a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          ) : (
            <Empty>Документів ще немає.</Empty>
          )}

          {data && (
            <CanDo hide action="documents">
              <form ref={formRef} onSubmit={upload} className="mt-4 border-t border-line pt-3">
                <h3 className="mb-2 font-semibold">Додати документ</h3>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label className="block">
                    <span className="label">Документ</span>
                    <select name="kind" className="field w-full" required defaultValue="">
                      <option value="" disabled>Оберіть…</option>
                      {data.kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
                    </select>
                  </label>
                  <label className="block">
                    <span className="label">Номер</span>
                    <input name="number" className="field w-full" maxLength={60} />
                  </label>
                  <label className="block">
                    <span className="label">Діє до</span>
                    <input name="valid_to" type="date" className="field w-full" />
                  </label>
                  <label className="block">
                    <span className="label">Скан-копія (PDF, JPG, PNG, до 10 МБ)</span>
                    <input name="file" type="file" accept=".pdf,.jpg,.jpeg,.png" className="block w-full text-[12px]" required />
                  </label>
                </div>
                {problem && <p role="alert" className="mt-2 text-red-700">{problem}</p>}
                <button className="btn mt-3" disabled={busy}>{busy ? "Надсилаю…" : "Надіслати на перевірку"}</button>
              </form>
            </CanDo>
          )}
        </section>
        {company.is_carrier && (
          <section className="sheet lg:col-span-2">
            <h2 className="mb-1 font-semibold">Відгуки замовників</h2>
            <p className="mb-3 text-[12px] text-quiet">
              Після доставки рейсу замовник ставить оцінку 1–5. Рейтинг бачать замовники, коли обирають серед пропозицій.
            </p>
            <CarrierReviewsList carrierId={company.id} />
          </section>
        )}
        {company.is_customer && (
          <section className="sheet lg:col-span-2">
            <h2 className="mb-1 font-semibold">Відгуки перевізників</h2>
            <p className="mb-3 text-[12px] text-quiet">
              Після доставки рейсу перевізник оцінює замовника: оплату, простої на точках, чесність ваги.
              Рейтинг бачать перевізники на карті замовлень. На кожен відгук можна один раз відповісти.
            </p>
            <CustomerReviewsList customerId={company.id} />
          </section>
        )}
      </div>
      {editing && (
        <CompanyForm company={company} onClose={() => setEditing(false)}
          onSaved={(c) => { setSaved(c); setEditing(false); }} />
      )}
    </>
  );
}
