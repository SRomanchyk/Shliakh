"use client";

import { Dialog, Problem, Row, useForm, type FormValues } from "@/components/FormKit";
import { RegistryNote, useRegistryLookup } from "@/components/RegistryLookup";
import { LEGAL_FORM } from "@/lib/choices";
import type { Company } from "@/lib/types";

/** С-1. Реквізити своєї компанії. Код ЄДРПОУ не змінюється; зміну назви бачить оператор. */
export default function CompanyForm({ company, onClose, onSaved }: { company: Company; onClose: () => void; onSaved: (c: Company) => void }) {
  const f = useForm<FormValues>({
    legal_form: company.legal_form, name: company.name, legal_address: company.legal_address, phone: company.phone,
    email: company.email, iban: company.iban, bank_name: company.bank_name, is_vat_payer: company.is_vat_payer,
    vat_number: company.vat_number,
  });
  const v = f.values;
  const registry = useRegistryLookup();
  const renamed = v.legal_form !== company.legal_form || String(v.name).trim() !== company.name;
  const text = (name: string, extra: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <input className="field" value={String(v[name] ?? "")} onChange={(e) => f.set(name, e.target.value)} {...extra} />
  );

  /** Реквізити з ЄДР підставляються в поля; зберігаються лише після «Зберегти». */
  async function fillFromRegistry() {
    const found = await registry.lookup(company.code);
    if (!found) return;
    if (LEGAL_FORM.some((o) => o.value === found.legal_form_code)) f.set("legal_form", found.legal_form_code);
    if (found.name) f.set("name", found.name);
    if (found.address) f.set("legal_address", found.address);
  }

  async function run() {
    const saved = await f.submit<Company>(`companies/${company.id}/edit`);
    if (saved) onSaved(saved);
  }

  return (
    <Dialog title="Реквізити компанії" onClose={onClose}
      footer={
        <>
          <button className="btn" disabled={f.busy} onClick={run}>{f.busy ? "Зберігаю…" : "Зберегти"}</button>
          <button className="btn-secondary" disabled={f.busy} onClick={onClose}>Скасувати</button>
        </>
      }>
      <Problem text={f.problem} />
      <Row label="ЄДРПОУ / РНОКПП" hint="Код не змінюється: це інша компанія">
        <span className="pt-1.5 font-semibold tabular-nums">{company.code}</span>
      </Row>
      {/* Поза <label> рядка: клік по підпису не має запускати платний запит до реєстру. */}
      <div className="grid grid-cols-1 gap-3 pb-1 sm:grid-cols-[170px_minmax(0,1fr)]">
        <span className="hidden sm:block" />
        <span className="flex flex-col items-start gap-0.5">
          <button type="button" className="btn-secondary" disabled={registry.busy || f.busy} onClick={fillFromRegistry}>
            {registry.busy ? "Шукаю…" : "Заповнити з ЄДР"}
          </button>
          <RegistryNote note={registry.note} />
        </span>
      </div>
      <Row label="Форма власності" error={f.err("legal_form")}>
        <select className="field" value={String(v.legal_form)} onChange={(e) => f.set("legal_form", e.target.value)}>
          {LEGAL_FORM.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      </Row>
      <Row label="Назва" error={f.err("name")} hint="Без форми власності, напр. «Агро-Схід»">{text("name", { maxLength: 200 })}</Row>
      {renamed && (
        <p className="mb-1 rounded border border-amber-200 bg-amber-50 px-3 py-1.5 text-[12px] text-amber-900">
          Зміну назви чи форми власності побачить оператор платформи й звірить з ЄДР.
        </p>
      )}
      <Row label="Юридична адреса" error={f.err("legal_address")}>{text("legal_address", { maxLength: 300 })}</Row>
      <Row label="Телефон" error={f.err("phone")}>{text("phone", { type: "tel", maxLength: 20, placeholder: "+380…" })}</Row>
      <Row label="E-mail" error={f.err("email")}>{text("email", { type: "email", maxLength: 254 })}</Row>
      <Row label="IBAN" error={f.err("iban")} hint="UA і 27 цифр; пробіли можна">{text("iban", { maxLength: 40 })}</Row>
      <Row label="Банк" error={f.err("bank_name")}>{text("bank_name", { maxLength: 200 })}</Row>
      <Row label="Платник ПДВ" error={f.err("is_vat_payer")}>
        <label className="flex items-center gap-1.5 pt-1">
          <input type="checkbox" checked={!!v.is_vat_payer} onChange={(e) => f.set("is_vat_payer", e.target.checked)} /> так
        </label>
      </Row>
      {v.is_vat_payer && (
        <Row label="ІПН платника ПДВ" error={f.err("vat_number")} hint="12 цифр (для ФОП — 10)">{text("vat_number", { inputMode: "numeric", maxLength: 12 })}</Row>
      )}
    </Dialog>
  );
}
