import { fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import type { Idle, IdlePoint } from "@/lib/types";

/** 1.5 → «1,5 год». */
export const fmtHours = (h: number | null | undefined) => (h == null ? "—" : `${fmtNum(h)} год`);

/** 275 → «4 год 35 хв». */
export function fmtMinutes(min: number | null | undefined): string {
  if (min == null) return "—";
  const h = Math.floor(min / 60);
  const m = min % 60;
  return [h && `${h} год`, (m || !h) && `${m} хв`].filter(Boolean).join(" ");
}

/** Умова угоди про простій одним реченням: як у замовленні, договорі-заявці й ТТН. */
export function idleTerms(freeHours: number, rate: number | null): string {
  const free = `${fmtHours(freeHours)} безкоштовно на кожній точці (завантаження й вивантаження)`;
  if (rate == null) return free;
  return rate > 0 ? `${free}; понад норму — ${fmtUah(rate)}/год` : `${free}; простій не оплачується`;
}

function stayText(p: IdlePoint): string {
  if (p.stay_min != null) return fmtMinutes(p.stay_min);
  if (p.elapsed_min != null) return `${fmtMinutes(p.elapsed_min)}, ще на точці`;
  return "—";
}

/** Блок «Простої» в картці рейсу: прибув, виїхав, на точці, понад норму, сума. */
export function TripIdle({ idle }: { idle: Idle }) {
  const rows: [string, IdlePoint][] = [
    ["Завантаження", idle.loading],
    ["Вивантаження", idle.unloading],
  ];
  const paid = idle.rate != null && idle.rate > 0;
  return (
    <section className="sheet">
      <div className="mb-2 flex flex-wrap items-baseline gap-x-3">
        <h2 className="text-[13px] font-semibold text-plum">Простої</h2>
        <span className="text-[12px] text-quiet">{idleTerms(idle.free_hours, idle.rate)}</span>
      </div>
      <div className="overflow-x-auto">
        <table className="list">
          <thead>
            <tr>
              <th>Точка</th>
              <th>Прибув</th>
              <th>Виїхав</th>
              <th>На точці</th>
              <th className="num">Понад норму</th>
              {idle.rate != null && <th className="num">Сума</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, p]) => (
              <tr key={label}>
                <td>{label}</td>
                <td>{fmtDateTime(p.arrived_at)}</td>
                <td>{fmtDateTime(p.departed_at)}</td>
                <td className="whitespace-nowrap">{stayText(p)}</td>
                <td className={`num whitespace-nowrap ${p.over_hours ? "font-semibold text-amber-800" : ""}`}>
                  {p.over_hours == null ? "—" : fmtHours(p.over_hours)}
                </td>
                {idle.rate != null && <td className="num whitespace-nowrap">{p.amount == null ? "—" : fmtUah(p.amount)}</td>}
              </tr>
            ))}
          </tbody>
          {idle.rate != null && (
            <tfoot>
              <tr className="font-semibold">
                <td colSpan={4}>Разом{idle.final ? "" : " (поки відомо)"}</td>
                <td className="num whitespace-nowrap">{fmtHours(idle.over_hours)}</td>
                <td className="num whitespace-nowrap">{fmtUah(idle.amount ?? 0)}</td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      <p className="mt-2 text-[11px] text-quiet">
        Час — з кроків рейсу: від прибуття до виїзду (на вивантаженні — до приймання). Понад норму рахуємо повними
        15 хвилинами.
        {paid && " Сума простою додається окремим рядком у рахунок на фрахт; у резерв оплати вона не входить і доплачується понад нього, без комісії платформи."}
        {" "}Не згодні з простоєм — відкрийте спір із причиною «Простій або запізнення».
      </p>
    </section>
  );
}
