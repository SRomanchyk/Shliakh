"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ControlPanel, DateRange, Empty, Loading } from "@/components/ui";
import { api, ApiError, useApi, useDebounced, withParams } from "@/lib/api";
import { fmtDate, fmtNum, fmtUah } from "@/lib/format";
import { CanDo } from "@/lib/session";
import type { FreightBillCandidates, FreightBillDoc } from "@/lib/types";

/** Перевізник вибирає доставлені ТТН одного замовника → «Сформувати рахунок і акт» (одна ТТН = один рядок).
 *  ТТН зі спором, без підпису одержувача чи вже в іншому документі показуються сірими з причиною. */
export default function FreightBillNewView() {
  const router = useRouter();
  const [customer, setCustomer] = useState("");
  const [order, setOrder] = useState("");
  const [query, setQuery] = useState("");
  const [range, setRange] = useState({ from: "", to: "" });
  const [picked, setPicked] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const q = useDebounced(query.trim());
  const ord = useDebounced(order.trim());
  const { data, error: loadError, loading } = useApi<FreightBillCandidates>(
    withParams("freight-bills/new", { customer, order: ord, q, date_from: range.from, date_to: range.to }),
  );
  if (!data) return <Loading error={loadError} loading={loading} />;

  const rows = data.results;
  const chosen = rows.filter((r) => picked.includes(r.id));
  const chosenCustomer = chosen[0]?.customer.id ?? null;
  const total = chosen.reduce((s, r) => s + Number(r.total), 0);
  const selectable = rows.filter((r) => !r.blocked && (chosenCustomer == null || r.customer.id === chosenCustomer));

  function toggle(id: number) {
    setError(null);
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const bill = await api<FreightBillDoc>("freight-bills/new", { method: "POST", body: { trip_ids: picked } });
      router.push(`/cabinet/finance/freight-bills/${bill.id}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
      setBusy(false);
    }
  }

  return (
    <>
      <ControlPanel title="Новий рахунок і акт на фрахт">
        <Link href="/cabinet/finance">← Фінанси</Link>
        <select className="field" aria-label="Замовник" value={customer} onChange={(e) => { setCustomer(e.target.value); setPicked([]); }}>
          <option value="">Усі замовники</option>
          {data.customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <input className="field w-28" inputMode="numeric" placeholder="№ замовлення" aria-label="№ замовлення"
          value={order} onChange={(e) => setOrder(e.target.value)} />
        <input type="search" className="field w-full sm:w-44" placeholder="№ ТТН" aria-label="Пошук ТТН"
          value={query} onChange={(e) => setQuery(e.target.value)} />
        <DateRange label="ТТН" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
      </ControlPanel>

      <div className="space-y-3 p-3 sm:p-4">
        <p className="text-[12px] text-quiet">
          Виберіть доставлені ТТН <b>одного замовника</b>: сформуються рахунок на оплату й акт виконаних робіт, одна ТТН — один
          рядок (фрахт, простій, доплати за зміну маршруту). Кожна ТТН може бути лише в одному документі. ТТН зі спором чи без
          підпису одержувача вибрати не можна; рейси власним транспортом рахунку не мають.
        </p>
        <div className="sheet overflow-x-auto">
          {rows.length ? (
            <table className="list min-w-[980px]">
              <thead>
                <tr>
                  <th>
                    <input type="checkbox" aria-label="Вибрати всі доступні"
                      checked={selectable.length > 0 && selectable.every((r) => picked.includes(r.id))}
                      onChange={(e) => setPicked(e.target.checked ? selectable.map((r) => r.id) : [])} />
                  </th>
                  <th>ТТН</th>
                  <th>Дата</th>
                  <th>Замовник</th>
                  <th>Замовлення</th>
                  <th>Маршрут</th>
                  <th className="num">Вага, т</th>
                  <th className="num">Фрахт</th>
                  <th className="num">Простій</th>
                  <th className="num">Зміна маршруту</th>
                  <th className="num">Разом</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const otherCustomer = chosenCustomer != null && r.customer.id !== chosenCustomer;
                  const disabled = !!r.blocked || otherCustomer;
                  return (
                    <tr key={r.id} className={disabled ? "text-quiet" : undefined}>
                      <td>
                        <input type="checkbox" aria-label={`Вибрати ТТН ${r.ttn_number}`} disabled={disabled && !picked.includes(r.id)}
                          checked={picked.includes(r.id)} onChange={() => toggle(r.id)}
                          title={r.blocked || (otherCustomer ? "Інший замовник: один документ — один платник" : "")} />
                      </td>
                      <td className="whitespace-nowrap">
                        <Link href={`/cabinet/trips/${r.id}`}>{r.ttn_number}</Link>
                        {r.blocked && <div className="text-[11px] text-red-800">{r.blocked}</div>}
                        {r.warnings.map((w) => <div key={w} className="text-[11px] text-amber-800">{w}</div>)}
                      </td>
                      <td className="whitespace-nowrap">{fmtDate(r.date, false)}</td>
                      <td>{r.customer.name}</td>
                      <td><Link href={`/cabinet/orders/${r.order.id}`}>№{r.order.number}</Link></td>
                      <td className="text-[12px]">{r.route}<div className="text-quiet">{r.cargo}</div></td>
                      <td className="num">{r.weight_t == null ? "—" : fmtNum(r.weight_t, 3)}</td>
                      <td className="num whitespace-nowrap">{fmtUah(r.freight)}<div className="text-[11px] text-quiet">{fmtNum(r.rate)} {r.rate_suffix}</div></td>
                      <td className="num whitespace-nowrap">{Number(r.idle) ? fmtUah(r.idle) : "—"}</td>
                      <td className="num whitespace-nowrap">{Number(r.redirect) ? fmtUah(r.redirect) : "—"}</td>
                      <td className="num whitespace-nowrap font-semibold">{fmtUah(r.total)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : (
            <Empty>Немає доставлених ТТН без рахунку за цим фільтром.</Empty>
          )}
        </div>
        <div className="sheet flex flex-wrap items-center gap-3 p-3">
          <span>
            Вибрано ТТН: <b>{chosen.length}</b>
            {chosen.length > 0 && <> · {chosen[0].customer.name} · разом приблизно <b>{fmtUah(total)}</b></>}
          </span>
          <span className="text-[12px] text-quiet">Точні суми (з актами коригування простою й ПДВ) — у сформованому документі.</span>
          <CanDo hide>
            <button className="btn ml-auto" disabled={busy || chosen.length === 0} onClick={submit}>
              Сформувати рахунок і акт
            </button>
          </CanDo>
          {error && <p role="alert" className="w-full text-red-700">{error}</p>}
        </div>
      </div>
    </>
  );
}
