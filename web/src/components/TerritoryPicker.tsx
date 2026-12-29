"use client";

import { useState } from "react";
import { useApi, useDebounced, withParams } from "@/lib/api";
import type { Territory } from "@/lib/types";

/** Офіційна адреса за КАТОТТГ: область → громада → населений пункт, або швидкий пошук за назвою.
 *  value — id населеного пункту; label — як його показати, поки списки ще не завантажені. */
export default function TerritoryPicker({
  value,
  label,
  onChange,
  error,
}: {
  value: number | null;
  label?: string;
  onChange: (t: Territory | null) => void;
  error?: string;
}) {
  const [oblast, setOblast] = useState("");
  const [hromada, setHromada] = useState("");
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<string>(label ?? "");
  const q = useDebounced(query.trim(), 300);

  const oblasts = useApi<Territory[]>("territories");
  const hromadas = useApi<Territory[]>(oblast ? withParams("territories", { oblast }) : null);
  const settlements = useApi<Territory[]>(hromada ? withParams("territories", { parent: hromada }) : null);
  const found = useApi<Territory[]>(q.length >= 2 ? withParams("territories", { q, oblast }) : null);
  const oblastObj = oblasts.data?.find((o) => String(o.id) === oblast);
  const isDemo = (oblasts.data ?? []).some((o) => o.is_demo);

  function choose(t: Territory) {
    onChange(t);
    setPicked(t.full_label);
    setQuery("");
  }

  return (
    <span className="flex flex-col gap-1.5">
      {value && picked && (
        <span className="flex items-center gap-2 rounded border border-line bg-neutral-50 px-2 py-1 text-[13px]">
          <span className="min-w-0 flex-1">{picked}</span>
          <button type="button" className="text-[12px] text-quiet hover:text-neutral-900" onClick={() => { onChange(null); setPicked(""); }}>змінити</button>
        </span>
      )}
      {!(value && picked) && (
        <>
          <span className="grid gap-1.5 sm:grid-cols-2">
            <select className="field" value={oblast} aria-label="Область" onChange={(e) => {
              setOblast(e.target.value);
              setHromada("");
              // Місто зі спеціальним статусом (Київ) — сама собі «область» і населений пункт
              const o = oblasts.data?.find((x) => String(x.id) === e.target.value);
              if (o?.category === "K") choose(o);
            }}>
              <option value="">— область —</option>
              {oblasts.data?.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
            </select>
            {oblastObj?.category !== "K" && (
              <select className="field" value={hromada} aria-label="Громада" disabled={!oblast} onChange={(e) => setHromada(e.target.value)}>
                <option value="">— громада —</option>
                {hromadas.data?.map((h) => <option key={h.id} value={h.id}>{h.label}</option>)}
              </select>
            )}
          </span>
          {hromada && (
            <select className="field" value="" aria-label="Населений пункт" onChange={(e) => {
              const t = settlements.data?.find((x) => String(x.id) === e.target.value);
              if (t) choose(t);
            }}>
              <option value="">— населений пункт —</option>
              {settlements.data?.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
            </select>
          )}
          <span className="relative">
            <input className="field w-full" placeholder="або почніть вводити назву: Мачухи, Кременчук…" value={query}
              onChange={(e) => setQuery(e.target.value)} aria-label="Пошук населеного пункту" />
            {q.length >= 2 && found.data && (
              <ul className="absolute z-20 mt-0.5 max-h-56 w-full overflow-y-auto rounded border border-line bg-white shadow">
                {found.data.length === 0 && <li className="px-2 py-1.5 text-quiet">Нічого не знайдено</li>}
                {found.data.map((t) => (
                  <li key={t.id}>
                    <button type="button" className="block w-full px-2 py-1.5 text-left hover:bg-neutral-100" onClick={() => choose(t)}>
                      {t.full_label}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </span>
        </>
      )}
      {isDemo && <span className="text-[11px] text-quiet">Зараз довідник — демо-набір (кілька областей). Повний КАТОТТГ підключимо з офіційного файлу.</span>}
      {error && <span className="text-[12px] text-red-700">{error}</span>}
    </span>
  );
}
