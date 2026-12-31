"use client";

import Link from "next/link";
import { useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import { Badge, ControlPanel, DateRange, Empty, LoadMore, Loading } from "@/components/ui";
import { type Page, useApi, useDebounced, usePagedList, withParams } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";
import type { Role, TtnRow } from "@/lib/types";

/** Реєстр ТТН (рішення 30.12.2026, хвиля 5): усі ТТН, де моя компанія — замовник, перевізник, відправник чи
 *  одержувач. Фільтри й сторінки — на сервері (GET /api/ttn/); Excel — ті самі рядки; пакетний друк вибраних. */

const ROLES: { value: Role; label: string }[] = [
  { value: "customer", label: "Замовник" },
  { value: "carrier", label: "Перевізник" },
  { value: "shipper", label: "Відправник" },
  { value: "consignee", label: "Одержувач" },
];
const ROLE_SHORT: Record<Role, string> = { customer: "замовник", carrier: "перевізник", shipper: "відправник", consignee: "одержувач" };
const SIGN_STATES = [
  { value: "unsigned", label: "Не підписано" },
  { value: "partial", label: "Підписано частково" },
  { value: "signed", label: "Підписав одержувач" },
];
const SIGN_TONE: Record<TtnRow["sign_state"], string> = { unsigned: "draft", partial: "pending", signed: "signed" };
/** Скільки ТТН друкувати за раз: кожна — два аркуші А4 і окремий запит на сервер. */
const PRINT_LIMIT = 50;

type Catalog = { cargo_types: { id: number; name: string }[] };

function Signatures({ s }: { s: TtnRow["signatures"] }) {
  const items: [string, string | null][] = [["відправник", s.shipper], ["водій", s.driver], ["одержувач", s.consignee]];
  return (
    <ul className="text-[11px] leading-tight">
      {items.map(([who, at]) => (
        <li key={who} className={at ? "" : "text-quiet"}>{at ? "✓" : "·"} {who}{at && <span className="text-quiet"> {fmtDateTime(at)}</span>}</li>
      ))}
    </ul>
  );
}

export default function TtnRegistryView() {
  const [query, setQuery] = useState("");
  const [partyInput, setPartyInput] = useState("");
  const [range, setRange] = useState({ from: "", to: "" });
  const [role, setRole] = useState("");
  const [sign, setSign] = useState("");
  const [cargo, setCargo] = useState("");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const q = useDebounced(query.trim());
  const party = useDebounced(partyInput.trim());
  const { data: cat } = useApi<Catalog>("catalog");

  const params = { q, party, date_from: range.from, date_to: range.to, role, sign, cargo };
  const list = usePagedList<TtnRow, Page<TtnRow>>(withParams("ttn", params));

  const toggle = (id: number) => setSelected((s) => {
    const next = new Set(s);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });
  const allShown = list.rows.length > 0 && list.rows.every((t) => selected.has(t.id));
  const toggleAll = () => setSelected((s) => {
    const next = new Set(s);
    for (const t of list.rows) {
      if (allShown) next.delete(t.id);
      else next.add(t.id);
    }
    return next;
  });
  const printIds = [...selected].slice(0, PRINT_LIMIT);

  return (
    <>
      <ControlPanel title="Реєстр ТТН">
        <input type="search" className="field w-full sm:w-56" placeholder="Пошук: № ТТН, код, авто, водій…" aria-label="Пошук ТТН"
          value={query} onChange={(e) => setQuery(e.target.value)} />
        <input type="search" className="field w-full sm:w-48" placeholder="Контрагент: назва чи ЄДРПОУ" aria-label="Контрагент"
          value={partyInput} onChange={(e) => setPartyInput(e.target.value)} />
        <DateRange label="Дата ТТН" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
        <select className="field w-auto" aria-label="Моя роль у ТТН" value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="">Моя роль: будь-яка</option>
          {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
        </select>
        <select className="field w-auto" aria-label="Стан підписів" value={sign} onChange={(e) => setSign(e.target.value)}>
          <option value="">Підписи: усі</option>
          {SIGN_STATES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
        <select className="field w-auto" aria-label="Вантаж" value={cargo} onChange={(e) => setCargo(e.target.value)}>
          <option value="">Вантаж: будь-який</option>
          {cat?.cargo_types.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <ExcelLink report="ttn" params={params} />
        {selected.size > 0 ? (
          <>
            <Link className="btn" href={`/cabinet/ttn/print?ids=${printIds.join(",")}`} target="_blank">
              Друкувати вибрані ({printIds.length})
            </Link>
            <button className="btn-secondary" onClick={() => setSelected(new Set())}>Зняти вибір</button>
            {selected.size > PRINT_LIMIT && <span className="text-[12px] text-amber-800">За раз — до {PRINT_LIMIT} ТТН</span>}
          </>
        ) : (
          <span className="text-[12px] text-quiet">Позначте ТТН, щоб надрукувати кілька підряд</span>
        )}
      </ControlPanel>
      <Loading error={list.error} loading={list.loading && !list.data} />
      {list.data && (list.rows.length ? (
        <div className={list.loading ? "opacity-60" : ""}>
          <div className="overflow-x-auto">
            <table className="list min-w-[1300px]">
              <thead>
                <tr>
                  <th><input type="checkbox" aria-label="Вибрати всі показані" checked={allShown} onChange={toggleAll} /></th>
                  <th>№ і дата ТТН</th>
                  <th>Відправник</th>
                  <th>Одержувач</th>
                  <th>Перевізник</th>
                  <th>Замовник</th>
                  <th>Авто й причіп</th>
                  <th>Водій</th>
                  <th>Вантаж</th>
                  <th className="num">Завант., т</th>
                  <th className="num">Вивант., т</th>
                  <th className="num">Недостача, т</th>
                  <th>Підписи е-ТТН</th>
                </tr>
              </thead>
              <tbody>
                {list.rows.map((t) => (
                  <tr key={t.id}>
                    <td><input type="checkbox" aria-label={`Вибрати ТТН ${t.ttn_number}`} checked={selected.has(t.id)} onChange={() => toggle(t.id)} /></td>
                    <td className="whitespace-nowrap">
                      <Link className="font-semibold" href={`/cabinet/trips/${t.id}/ttn`}>{t.ttn_number}</Link>
                      <div className="text-[12px]">{fmtDate(t.date)}</div>
                      <div className="text-[11px] text-quiet">
                        <Link href={`/cabinet/trips/${t.id}`}>рейс {t.order_ref}</Link> · {t.platform_code}
                      </div>
                      <div className="text-[11px] text-quiet">{t.my_roles.map((r) => ROLE_SHORT[r]).join(", ")}</div>
                    </td>
                    <td>{t.shipper.title}<div className="text-[11px] text-quiet">{t.shipper.code}</div></td>
                    <td>{t.consignee.title}<div className="text-[11px] text-quiet">{t.consignee.code}</div></td>
                    <td>{t.carrier.title}<div className="text-[11px] text-quiet">{t.carrier.code}</div></td>
                    <td>{t.customer.title}</td>
                    <td className="whitespace-nowrap">{t.tractor}{t.trailer && <div className="text-quiet">{t.trailer}</div>}</td>
                    <td>{t.driver}</td>
                    <td>{t.cargo}<div className="text-[11px] text-quiet">{t.status_display}</div></td>
                    <td className="num">{t.loaded_t != null ? fmtNum(t.loaded_t, 3) : "—"}</td>
                    <td className="num">{t.unloaded_t != null ? fmtNum(t.unloaded_t, 3) : "—"}</td>
                    <td className={`num ${t.shortage_t && t.shortage_t > 0 ? "font-semibold text-red-700" : ""}`}>
                      {t.shortage_t != null ? fmtNum(t.shortage_t, 3) : "—"}
                    </td>
                    <td><Badge code={SIGN_TONE[t.sign_state]}>{t.sign_state_display}</Badge><Signatures s={t.signatures} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <LoadMore shown={list.rows.length} total={list.count} hasMore={list.hasMore} loading={list.loading} onMore={list.more} />
        </div>
      ) : (
        <Empty>{list.loading ? "Завантаження…" : "Немає ТТН за цим фільтром."}</Empty>
      ))}
    </>
  );
}
