"use client";

import Link from "next/link";
import { useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import { Badge, ControlPanel, DateRange, Empty, LoadMore, Loading } from "@/components/ui";
import { type Page, useApi, useDebounced, usePagedList, withParams } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";
import type { Role, TtnRow } from "@/lib/types";
import { useAccess } from "@/lib/session";

/** Р РµС”СЃС‚СЂ РўРўРќ (СЂС–С€РµРЅРЅСЏ 30.12.2026, С…РІРёР»СЏ 5): СѓСЃС– РўРўРќ, РґРµ РјРѕСЏ РєРѕРјРїР°РЅС–СЏ вЂ” Р·Р°РјРѕРІРЅРёРє, РїРµСЂРµРІС–Р·РЅРёРє, РІС–РґРїСЂР°РІРЅРёРє С‡Рё
 *  РѕРґРµСЂР¶СѓРІР°С‡. Р¤С–Р»СЊС‚СЂРё Р№ СЃС‚РѕСЂС–РЅРєРё вЂ” РЅР° СЃРµСЂРІРµСЂС– (GET /api/ttn/); Excel вЂ” С‚С– СЃР°РјС– СЂСЏРґРєРё; РїР°РєРµС‚РЅРёР№ РґСЂСѓРє РІРёР±СЂР°РЅРёС…. */

const ROLES: { value: Role; label: string }[] = [
  { value: "customer", label: "Р—Р°РјРѕРІРЅРёРє" },
  { value: "carrier", label: "РџРµСЂРµРІС–Р·РЅРёРє" },
  { value: "shipper", label: "Р’С–РґРїСЂР°РІРЅРёРє" },
  { value: "consignee", label: "РћРґРµСЂР¶СѓРІР°С‡" },
];
const ROLE_SHORT: Record<Role, string> = { customer: "Р·Р°РјРѕРІРЅРёРє", carrier: "РїРµСЂРµРІС–Р·РЅРёРє", shipper: "РІС–РґРїСЂР°РІРЅРёРє", consignee: "РѕРґРµСЂР¶СѓРІР°С‡" };
const SIGN_STATES = [
  { value: "unsigned", label: "РќРµ РїС–РґРїРёСЃР°РЅРѕ" },
  { value: "partial", label: "РџС–РґРїРёСЃР°РЅРѕ С‡Р°СЃС‚РєРѕРІРѕ" },
  { value: "signed", label: "РџС–РґРїРёСЃР°РІ РѕРґРµСЂР¶СѓРІР°С‡" },
];
const SIGN_TONE: Record<TtnRow["sign_state"], string> = { unsigned: "draft", partial: "pending", signed: "signed" };
/** РЎРєС–Р»СЊРєРё РўРўРќ РґСЂСѓРєСѓРІР°С‚Рё Р·Р° СЂР°Р·: РєРѕР¶РЅР° вЂ” РґРІР° Р°СЂРєСѓС€С– Рђ4 С– РѕРєСЂРµРјРёР№ Р·Р°РїРёС‚ РЅР° СЃРµСЂРІРµСЂ. */
const PRINT_LIMIT = 50;

type Catalog = { cargo_types: { id: number; name: string }[] };

function Signatures({ s }: { s: TtnRow["signatures"] }) {
  const items: [string, string | null][] = [["РІС–РґРїСЂР°РІРЅРёРє", s.shipper], ["РІРѕРґС–Р№", s.driver], ["РѕРґРµСЂР¶СѓРІР°С‡", s.consignee]];
  return (
    <ul className="text-[11px] leading-tight">
      {items.map(([who, at]) => (
        <li key={who} className={at ? "" : "text-quiet"}>{at ? "вњ“" : "В·"} {who}{at && <span className="text-quiet"> {fmtDateTime(at)}</span>}</li>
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
  const [billed, setBilled] = useState(""); // СЂР°С…СѓРЅРѕРє С– Р°РєС‚ РЅР° С„СЂР°С…С‚: yes вЂ” Сѓ СЂР°С…СѓРЅРєСѓ, no вЂ” С‰Рµ РЅРµ РІ СЂР°С…СѓРЅРєСѓ
  const money = useAccess().seesMoney;
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const q = useDebounced(query.trim());
  const party = useDebounced(partyInput.trim());
  const { data: cat } = useApi<Catalog>("catalog");

  const params = { q, party, date_from: range.from, date_to: range.to, role, sign, cargo, billed };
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
      <ControlPanel title="Р РµС”СЃС‚СЂ РўРўРќ">
        <input type="search" className="field w-full sm:w-56" placeholder="РџРѕС€СѓРє: в„– РўРўРќ, РєРѕРґ, Р°РІС‚Рѕ, РІРѕРґС–Р№вЂ¦" aria-label="РџРѕС€СѓРє РўРўРќ"
          value={query} onChange={(e) => setQuery(e.target.value)} />
        <input type="search" className="field w-full sm:w-48" placeholder="РљРѕРЅС‚СЂР°РіРµРЅС‚: РЅР°Р·РІР° С‡Рё Р„Р”Р РџРћРЈ" aria-label="РљРѕРЅС‚СЂР°РіРµРЅС‚"
          value={partyInput} onChange={(e) => setPartyInput(e.target.value)} />
        <DateRange label="Р”Р°С‚Р° РўРўРќ" from={range.from} to={range.to} onChange={(from, to) => setRange({ from, to })} />
        <select className="field w-auto" aria-label="РњРѕСЏ СЂРѕР»СЊ Сѓ РўРўРќ" value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="">РњРѕСЏ СЂРѕР»СЊ: Р±СѓРґСЊ-СЏРєР°</option>
          {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
        </select>
        <select className="field w-auto" aria-label="РЎС‚Р°РЅ РїС–РґРїРёСЃС–РІ" value={sign} onChange={(e) => setSign(e.target.value)}>
          <option value="">РџС–РґРїРёСЃРё: СѓСЃС–</option>
          {SIGN_STATES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
        <select className="field w-auto" aria-label="Р’Р°РЅС‚Р°Р¶" value={cargo} onChange={(e) => setCargo(e.target.value)}>
          <option value="">Р’Р°РЅС‚Р°Р¶: Р±СѓРґСЊ-СЏРєРёР№</option>
          {cat?.cargo_types.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        {money && (
          <select className="field w-auto" aria-label="Р Р°С…СѓРЅРѕРє РЅР° С„СЂР°С…С‚" value={billed} onChange={(e) => setBilled(e.target.value)}>
            <option value="">Р Р°С…СѓРЅРѕРє РЅР° С„СЂР°С…С‚: СѓСЃС–</option>
            <option value="yes">РЈ СЂР°С…СѓРЅРєСѓ Р№ Р°РєС‚С–</option>
            <option value="no">Р”РѕСЃС‚Р°РІР»РµРЅС–, С‰Рµ РЅРµ РІ СЂР°С…СѓРЅРєСѓ</option>
          </select>
        )}
        <ExcelLink report="ttn" params={params} />
        {selected.size > 0 ? (
          <>
            <Link className="btn" href={`/cabinet/ttn/print?ids=${printIds.join(",")}`} target="_blank">
              Р”СЂСѓРєСѓРІР°С‚Рё РІРёР±СЂР°РЅС– ({printIds.length})
            </Link>
            <button className="btn-secondary" onClick={() => setSelected(new Set())}>Р—РЅСЏС‚Рё РІРёР±С–СЂ</button>
            {selected.size > PRINT_LIMIT && <span className="text-[12px] text-amber-800">Р—Р° СЂР°Р· вЂ” РґРѕ {PRINT_LIMIT} РўРўРќ</span>}
          </>
        ) : (
          <span className="text-[12px] text-quiet">РџРѕР·РЅР°С‡С‚Рµ РўРўРќ, С‰РѕР± РЅР°РґСЂСѓРєСѓРІР°С‚Рё РєС–Р»СЊРєР° РїС–РґСЂСЏРґ</span>
        )}
      </ControlPanel>
      <Loading error={list.error} loading={list.loading && !list.data} />
      {list.data && (list.rows.length ? (
        <div className={list.loading ? "opacity-60" : ""}>
          <div className="overflow-x-auto">
            <table className="list min-w-[1300px]">
              <thead>
                <tr>
                  <th><input type="checkbox" aria-label="Р’РёР±СЂР°С‚Рё РІСЃС– РїРѕРєР°Р·Р°РЅС–" checked={allShown} onChange={toggleAll} /></th>
                  <th>в„– С– РґР°С‚Р° РўРўРќ</th>
                  <th>Р’С–РґРїСЂР°РІРЅРёРє</th>
                  <th>РћРґРµСЂР¶СѓРІР°С‡</th>
                  <th>РџРµСЂРµРІС–Р·РЅРёРє</th>
                  <th>Р—Р°РјРѕРІРЅРёРє</th>
                  <th>РђРІС‚Рѕ Р№ РїСЂРёС‡С–Рї</th>
                  <th>Р’РѕРґС–Р№</th>
                  <th>Р’Р°РЅС‚Р°Р¶</th>
                  <th className="num">Р—Р°РІР°РЅС‚., С‚</th>
                  <th className="num">Р’РёРІР°РЅС‚., С‚</th>
                  <th className="num">РќРµРґРѕСЃС‚Р°С‡Р°, С‚</th>
                  <th>РџС–РґРїРёСЃРё Рµ-РўРўРќ</th>
                  {money && <th>Р Р°С…СѓРЅРѕРє РЅР° С„СЂР°С…С‚</th>}
                </tr>
              </thead>
              <tbody>
                {list.rows.map((t) => (
                  <tr key={t.id}>
                    <td><input type="checkbox" aria-label={`Р’РёР±СЂР°С‚Рё РўРўРќ ${t.ttn_number}`} checked={selected.has(t.id)} onChange={() => toggle(t.id)} /></td>
                    <td className="whitespace-nowrap">
                      <Link className="font-semibold" href={`/cabinet/trips/${t.id}/ttn`}>{t.ttn_number}</Link>
                      <div className="text-[12px]">{fmtDate(t.date)}</div>
                      <div className="text-[11px] text-quiet">
                        <Link href={`/cabinet/trips/${t.id}`}>СЂРµР№СЃ {t.order_ref}</Link> В· {t.platform_code}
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
                    <td className="num">{t.loaded_t != null ? fmtNum(t.loaded_t, 3) : "вЂ”"}</td>
                    <td className="num">{t.unloaded_t != null ? fmtNum(t.unloaded_t, 3) : "вЂ”"}</td>
                    <td className={`num ${t.shortage_t && t.shortage_t > 0 ? "font-semibold text-red-700" : ""}`}>
                      {t.shortage_t != null ? fmtNum(t.shortage_t, 3) : "вЂ”"}
                    </td>
                    <td><Badge code={SIGN_TONE[t.sign_state]}>{t.sign_state_display}</Badge><Signatures s={t.signatures} /></td>
                    {money && (
                      <td className="whitespace-nowrap text-[12px]">
                        {t.freight_bill ? (
                          <Link href={`/cabinet/finance/freight-bills/${t.freight_bill.id}`} title={t.freight_bill.state_display}>
                            в„– {t.freight_bill.invoice_number} / {t.freight_bill.act_number}
                          </Link>
                        ) : t.billable ? (
                          <span className="text-quiet">С‰Рµ РЅРµ РІ СЂР°С…СѓРЅРєСѓ</span>
                        ) : (
                          <span className="text-quiet">вЂ”</span>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <LoadMore shown={list.rows.length} total={list.count} hasMore={list.hasMore} loading={list.loading} onMore={list.more} />
        </div>
      ) : (
        <Empty>{list.loading ? "Р—Р°РІР°РЅС‚Р°Р¶РµРЅРЅСЏвЂ¦" : "РќРµРјР°С” РўРўРќ Р·Р° С†РёРј С„С–Р»СЊС‚СЂРѕРј."}</Empty>
      ))}
    </>
  );
}
