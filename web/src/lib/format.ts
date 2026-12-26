/** Українські формати чисел, грошей і дат. */

const nf = (digits: number) =>
  new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 0, maximumFractionDigits: digits });

export const fmtNum = (v: number | null | undefined, digits = 2) => (v == null ? "—" : nf(digits).format(v));
export const fmtT = (v: number | null | undefined) => (v == null ? "—" : `${nf(3).format(v)} т`);
const uah = new Intl.NumberFormat("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
/** Гроші: цілі гривні без копійок, інакше завжди дві цифри копійок («1 462,50 грн»). */
export const fmtUah = (v: number | null | undefined) =>
  v == null ? "—" : `${Number.isInteger(v) ? nf(0).format(v) : uah.format(v)} грн`;

const two = (n: number) => String(n).padStart(2, "0");

/** "2026-12-16" → "16.12.2026" */
export function fmtDate(v: string | null | undefined, withYear = true): string {
  if (!v) return "—";
  const [y, m, d] = v.slice(0, 10).split("-");
  return withYear ? `${d}.${m}.${y}` : `${d}.${m}`;
}

/** ISO-час → "16.12 14:30" за київським часом браузера. */
export function fmtDateTime(v: string | null | undefined, withYear = false): string {
  if (!v) return "—";
  const d = new Date(v);
  const date = `${two(d.getDate())}.${two(d.getMonth() + 1)}${withYear ? `.${d.getFullYear()}` : ""}`;
  return `${date} ${two(d.getHours())}:${two(d.getMinutes())}`;
}

export function fmtPeriod(from: string, to: string): string {
  return from === to ? fmtDate(from) : `${fmtDate(from, false)}–${fmtDate(to)}`;
}

/** Скільки днів до дати (від'ємне — прострочено). */
export function daysUntil(v: string): number {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.round((new Date(`${v.slice(0, 10)}T00:00:00`).getTime() - today.getTime()) / 86_400_000);
}
