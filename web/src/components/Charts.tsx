"use client";

import Link from "next/link";

/**
 * Прості графіки для дашбордів без сторонніх пакетів: стовпчики за днями (з лінією тренду),
 * горизонтальні смуги «топ», теплова таблиця «день тижня × година» і плитка з цифрою.
 * Кольори — teal (основний) і plum (тренд), як у решті кабінету.
 */

export type BarItem = { key: string; label: string; value: number; href?: string; title?: string };

/** Плитка з цифрою; клік — до списку рейсів із відповідним фільтром. */
export function StatTile({ label, value, hint, href, warn }: { label: string; value: string; hint?: string; href?: string; warn?: boolean }) {
  const body = (
    <>
      <div className="text-[12px] text-quiet">{label}</div>
      <div className={`text-[20px] font-semibold tabular-nums ${warn ? "text-amber-800" : ""}`}>{value}</div>
      {hint && <div className="text-[11px] text-quiet">{hint}</div>}
    </>
  );
  const cls = "sheet block min-w-36 flex-1 p-3 text-neutral-900";
  return href ? (
    <Link href={href} className={`${cls} hover:border-teal hover:text-neutral-900`}>{body}</Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}

/** Ковзне середнє за 7 точок — лінія тренду поверх стовпчиків. */
function movingAverage(values: number[], window = 7): number[] {
  return values.map((_, i) => {
    const part = values.slice(Math.max(0, i - window + 1), i + 1);
    return part.reduce((s, v) => s + v, 0) / part.length;
  });
}

/** Вертикальні стовпчики (дні чи тижні). trend — лінія ковзного середнього. */
export function Bars({
  items,
  format,
  trend = false,
  height = 140,
  empty = "Немає даних за період.",
}: {
  items: BarItem[];
  format: (v: number) => string;
  trend?: boolean;
  height?: number;
  empty?: string;
}) {
  const max = Math.max(0, ...items.map((i) => i.value));
  if (!items.length || max === 0) return <p className="py-6 text-center text-quiet">{empty}</p>;
  const avg = trend && items.length > 2 ? movingAverage(items.map((i) => i.value)) : null;
  const every = Math.max(1, Math.ceil(items.length / 10)); // підписів по осі — не більше ~10
  const n = items.length;
  return (
    <div className="overflow-x-auto">
      <div style={{ minWidth: `${Math.min(n * 10, 900)}px` }}>
        <div className="relative flex items-end gap-px border-b border-edge" style={{ height }}>
          {items.map((i) => {
            const h = `${(i.value / max) * 100}%`;
            const title = i.title ?? `${i.label}: ${format(i.value)}`;
            const bar = <span className="block w-full rounded-t-sm bg-teal group-hover:bg-teal-dark" style={{ height: h, minHeight: i.value ? 2 : 0 }} />;
            return i.href ? (
              <Link key={i.key} href={i.href} title={title} aria-label={title} className="group flex h-full min-w-0 flex-1 items-end">
                {bar}
              </Link>
            ) : (
              <span key={i.key} title={title} className="group flex h-full min-w-0 flex-1 items-end">{bar}</span>
            );
          })}
          {avg && (
            <svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox={`0 0 ${n} 100`} preserveAspectRatio="none" aria-hidden>
              <polyline
                fill="none"
                stroke="var(--color-plum)"
                strokeWidth="2"
                vectorEffect="non-scaling-stroke"
                points={avg.map((v, k) => `${k + 0.5},${100 - (v / max) * 100}`).join(" ")}
              />
            </svg>
          )}
        </div>
        <div className="flex gap-px pt-1 text-[10px] text-quiet">
          {items.map((i, k) => (
            <span key={i.key} className="min-w-0 flex-1 overflow-visible text-center whitespace-nowrap">
              {k % every === 0 ? i.label : ""}
            </span>
          ))}
        </div>
      </div>
      <p className="mt-1 text-[11px] text-quiet">
        Найбільше: {format(max)}
        {avg && <> · <span className="text-plum">лінія</span> — середнє за 7 {items.length > 62 ? "тижнів" : "днів"}</>}
      </p>
    </div>
  );
}

export type TopItem = { key: string; label: string; value: number; text: string; sub?: string; href?: string };

/** Горизонтальні смуги «топ»: найбільше значення — на всю ширину. */
export function TopBars({ items, empty = "Немає даних за період.", tone = "teal" }: { items: TopItem[]; empty?: string; tone?: "teal" | "plum" }) {
  const max = Math.max(0, ...items.map((i) => i.value));
  if (!items.length) return <p className="py-6 text-center text-quiet">{empty}</p>;
  return (
    <ul className="flex flex-col gap-1.5">
      {items.map((i) => {
        const label = i.href ? <Link href={i.href}>{i.label}</Link> : i.label;
        return (
          <li key={i.key}>
            <div className="flex flex-wrap items-baseline gap-x-2 text-[13px]">
              <span className="min-w-0 flex-1 truncate" title={i.label}>{label}</span>
              <span className="font-semibold tabular-nums">{i.text}</span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-neutral-100">
              <div className={`h-full rounded-full ${tone === "plum" ? "bg-plum" : "bg-teal"}`} style={{ width: `${max ? (i.value / max) * 100 : 0}%` }} />
            </div>
            {i.sub && <div className="text-[11px] text-quiet">{i.sub}</div>}
          </li>
        );
      })}
    </ul>
  );
}

const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"];

/** Теплова таблиця: рядки — дні тижня (1 — понеділок), стовпці — години 0–23. */
export function HeatTable({ cells }: { cells: { weekday: number; hour: number; cars: number }[] }) {
  const grid = Array.from({ length: 7 }, () => Array<number>(24).fill(0));
  for (const c of cells) if (c.weekday >= 1 && c.weekday <= 7 && c.hour >= 0 && c.hour < 24) grid[c.weekday - 1][c.hour] += c.cars;
  const max = Math.max(0, ...grid.flat());
  if (!max) return <p className="py-6 text-center text-quiet">Машин за період не було.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="border-separate border-spacing-0.5 text-[10px]" aria-label="Машини за днями тижня й годинами прибуття">
        <thead>
          <tr>
            <th />
            {Array.from({ length: 24 }, (_, h) => (
              <th key={h} scope="col" className="w-6 font-normal text-quiet">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {grid.map((row, d) => (
            <tr key={d}>
              <th scope="row" className="pr-1 text-left font-normal text-quiet">{WEEKDAYS[d]}</th>
              {row.map((v, h) => (
                <td
                  key={h}
                  title={`${WEEKDAYS[d]}, ${h}:00–${h}:59 — машин: ${v}`}
                  className={`h-6 w-6 rounded-sm text-center tabular-nums ${v / max > 0.55 ? "text-white" : "text-neutral-700"}`}
                  style={{ background: v ? `color-mix(in srgb, var(--color-teal) ${Math.round(15 + (v / max) * 85)}%, white)` : "var(--color-page)" }}
                >
                  {v || ""}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-1 text-[11px] text-quiet">Чим темніше — тим більше машин прибуло в цю годину. Найбільше: {max}.</p>
    </div>
  );
}
