// Дрібні спільні частини для перевізників: позначка рівня і зірочки.

import type { Carrier } from "@/data/demo";

export function LevelBadge({ carrier }: { carrier: Carrier }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${
        carrier.level === 3 ? "bg-neutral-900 text-teal-300" : "bg-teal-100 text-teal-900"
      }`}
    >
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
        <path d="m9 12 2 2 4-4" />
      </svg>
      Рівень {carrier.level} · {carrier.levelLabel}
    </span>
  );
}

export function Star({ filled = true, size = 16 }: { filled?: boolean; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill={filled ? "#f59e0b" : "#e5e5e5"} aria-hidden="true">
      <path d="m12 2 3 6.5 7 .8-5.2 4.8 1.4 7L12 17.6 5.8 21l1.4-7L2 9.3l7-.8z" />
    </svg>
  );
}

export function Stars({ value }: { value: number }) {
  return (
    <span className="inline-flex" role="img" aria-label={`${value} з 5`}>
      {[1, 2, 3, 4, 5].map((i) => (
        <Star key={i} filled={i <= Math.round(value)} />
      ))}
    </span>
  );
}

export const num = (n: number) => n.toLocaleString("uk-UA");
