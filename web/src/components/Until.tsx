import { daysUntil, fmtDate } from "@/lib/format";

/** За скільки днів до кінця строку документа попереджати. */
export const EXPIRY_WARN_DAYS = 30;

/** Строк спливає (менше EXPIRY_WARN_DAYS днів) або вже минув. */
export function isExpiring(date: string | null | undefined): boolean {
  return !!date && daysUntil(date) <= EXPIRY_WARN_DAYS;
}

/** Дата з попередженням: жовта — менше 30 днів, червона — прострочено. */
export default function Until({ date }: { date: string | null }) {
  if (!date) return <span className="text-quiet">—</span>;
  const d = daysUntil(date);
  const tone = d < 0 ? "text-red-700 font-semibold" : d <= EXPIRY_WARN_DAYS ? "text-amber-800 font-semibold" : "";
  const hint = d < 0 ? "прострочено" : d <= EXPIRY_WARN_DAYS ? `залишилось ${d} дн.` : undefined;
  return (
    <span className={tone} title={hint}>
      {fmtDate(date)}
      {hint && <span className="ml-1 text-[11px]">({hint})</span>}
    </span>
  );
}
