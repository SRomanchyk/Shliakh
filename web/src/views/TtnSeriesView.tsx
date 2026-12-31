"use client";

import { useState } from "react";
import CompanyTabs from "@/components/CompanyTabs";
import { Problem, Row } from "@/components/FormKit";
import { ControlPanel, Loading } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { useSession } from "@/lib/session";
import type { TtnSeries } from "@/lib/types";

/** «Компанія → Серія ТТН» (хвиля 5): префікс і початковий номер ТТН вантажовідправника. Номер ТТН —
 * «<префікс>-<рік>-<6 цифр>», напр. ПКХП-2027-000123. Змінює адміністратор компанії, бачать усі. */
export default function TtnSeriesView() {
  const { company } = useSession();
  const { data, error, loading, reload } = useApi<TtnSeries>(`companies/${company.id}/ttn-series`);
  return (
    <>
      <ControlPanel crumbs={[{ label: "Компанія", href: "/cabinet/company" }]} title="Серія ТТН" />
      <CompanyTabs active="ttn" />
      {!data ? <Loading error={error} loading={loading} /> : <SeriesForm key={`${data.prefix}|${data.start_number}`} data={data} onSaved={reload} />}
    </>
  );
}

function SeriesForm({ data, onSaved }: { data: TtnSeries; onSaved: () => void }) {
  const [prefix, setPrefix] = useState(data.prefix);
  const [start, setStart] = useState(String(data.start_number));
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setProblem(null);
    setErrors({});
    setDone(false);
    try {
      await api(`companies/${data.company}/ttn-series`, { method: "POST", body: { prefix, start_number: start } });
      setDone(true);
      onSaved();
    } catch (err) {
      if (err instanceof ApiError) {
        const d = err.data as { errors?: Record<string, string[]> } | undefined;
        if (d?.errors) setErrors(d.errors);
        setProblem(err.message);
      } else setProblem("Немає зв’язку із сервером.");
    } finally {
      setBusy(false);
    }
  }

  const shownPrefix = (prefix.trim().toUpperCase() || data.suggested_prefix);
  return (
    <div className="grid gap-3 p-3 sm:gap-4 sm:p-4 xl:grid-cols-2">
      <section className="sheet">
        <h2 className="mb-1 font-semibold">Як нумеруються ваші ТТН</h2>
        <p className="text-[13px]">
          Кожна ТТН, де ваша компанія — вантажовідправник, отримує номер у вашій серії на рік:{" "}
          <b>префікс-рік-номер</b>. Нумерація з 1 січня починається спочатку.
        </p>
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[13px]">
          <dt className="text-quiet">Наступний номер</dt><dd><b>{data.next_number}</b></dd>
          <dt className="text-quiet">Видано у {data.year} році</dt><dd>{data.last_issued ? `до № ${data.last_issued}` : "ще жодної"}</dd>
        </dl>
        <p className="mt-3 text-[12px] text-quiet">
          Крім номера, кожна ТТН має внутрішній код платформи (напр. SHL-K7Q2-MX4D) — для пошуку й майбутнього QR-коду.
        </p>
        {!data.is_shipper && <p className="mt-2 text-[12px] text-amber-800">Ваша компанія зараз не має ролі вантажовідправника.</p>}
      </section>

      <form className="sheet" onSubmit={save}>
        <h2 className="mb-2 font-semibold">Налаштування серії</h2>
        <Problem text={problem} />
        {done && <p role="status" className="mb-2 rounded border border-green-200 bg-green-50 px-3 py-2 text-green-800">Збережено.</p>}
        <Row label="Префікс" error={errors.prefix?.[0]} hint={`Великі літери й цифри, до 10 знаків. Порожньо — з назви: ${data.suggested_prefix}`}>
          <input className="field" value={prefix} maxLength={10} disabled={!data.can_edit}
            onChange={(e) => setPrefix(e.target.value.toUpperCase())} placeholder={data.suggested_prefix} />
        </Row>
        <Row label="Початковий номер" error={errors.start_number?.[0]}
          hint="Напр. щоб продовжити паперову нумерацію. Діє, якщо більший за останній виданий номер року">
          <input className="field" inputMode="numeric" value={start} disabled={!data.can_edit} onChange={(e) => setStart(e.target.value)} />
        </Row>
        <p className="my-2 text-[12px] text-quiet">
          Так виглядатиме номер: <b>{shownPrefix}-{data.year}-{String(Math.max(data.last_issued + 1, Number(start) || 1)).padStart(6, "0")}</b>
        </p>
        {data.can_edit ? (
          <button className="btn" disabled={busy}>Зберегти</button>
        ) : (
          <p className="text-[12px] text-quiet">Серію ТТН змінює лише адміністратор компанії.</p>
        )}
      </form>
    </div>
  );
}
