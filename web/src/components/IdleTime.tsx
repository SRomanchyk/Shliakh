import { fmtDateTime, fmtNum, fmtUah } from "@/lib/format";
import type { Idle, IdlePoint, IdleTerms } from "@/lib/types";

/** 1.5 → «1,5 год». */
export const fmtHours = (h: number | null | undefined) => (h == null ? "—" : `${fmtNum(h)} год`);

/** 275 → «4 год 35 хв». */
export function fmtMinutes(min: number | null | undefined): string {
  if (min == null) return "—";
  const h = Math.floor(min / 60);
  const m = min % 60;
  return [h && `${h} год`, (m || !h) && `${m} хв`].filter(Boolean).join(" ");
}

function rateText(rate: number | null): string {
  if (rate == null) return "";
  return rate > 0 ? `понад норму — ${fmtUah(rate)}/год` : "простій не оплачується";
}

/** Норма однієї точки: «3 год безкоштовно, понад норму — 350 грн/год». */
export function pointTerms(freeHours: number, rate: number | null): string {
  return [`${fmtHours(freeHours)} безкоштовно`, rateText(rate)].filter(Boolean).join(", ");
}

/** Умова угоди про простій одним реченням: як у замовленні, договорі-заявці й ТТН. Норма окрема для
 * завантаження й вивантаження; якщо вони однакові — одним реченням «на кожній точці». */
export function idleTerms(t: IdleTerms): string {
  if (t.loading_free_hours === t.unloading_free_hours && t.loading_idle_rate === t.unloading_idle_rate) {
    const free = `${fmtHours(t.loading_free_hours)} безкоштовно на кожній точці (завантаження й вивантаження)`;
    return [free, rateText(t.loading_idle_rate)].filter(Boolean).join("; ");
  }
  return `завантаження — ${pointTerms(t.loading_free_hours, t.loading_idle_rate)}; `
    + `вивантаження — ${pointTerms(t.unloading_free_hours, t.unloading_idle_rate)}`;
}

/** Та сама умова з простоїв рейсу (норма в кожній точці). */
export function tripIdleTerms(idle: Idle): string {
  return idleTerms({
    loading_free_hours: idle.loading.free_hours, loading_idle_rate: idle.loading.rate,
    unloading_free_hours: idle.unloading.free_hours, unloading_idle_rate: idle.unloading.rate,
  });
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
  const money = idle.amount != null; // ставки й суми бачать лише замовник і перевізник
  const paid = rows.some(([, p]) => p.rate != null && p.rate > 0);
  return (
    <section className="sheet">
      <div className="mb-2 flex flex-wrap items-baseline gap-x-3">
        <h2 className="text-[13px] font-semibold text-plum">Простої</h2>
        <span className="text-[12px] text-quiet">{tripIdleTerms(idle)}</span>
      </div>
      <div className="overflow-x-auto">
        <table className="list">
          <thead>
            <tr>
              <th>Точка</th>
              <th>Норма</th>
              <th>Прибув</th>
              <th>Виїхав</th>
              <th>На точці</th>
              <th className="num">Понад норму</th>
              {money && <th className="num">Сума</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, p]) => (
              <tr key={label}>
                <td>
                  {label}
                  {/* ПС-17: простій рахується як звичайно, але видно, що стоянка припала на тривогу */}
                  {p.air_alert && <div className="text-[11px] font-semibold text-red-700">під час повітряної тривоги</div>}
                </td>
                <td className="text-[12px]">{pointTerms(p.free_hours, p.rate)}</td>
                <td>{fmtDateTime(p.arrived_at)}</td>
                <td>{fmtDateTime(p.departed_at)}</td>
                <td className="whitespace-nowrap">{stayText(p)}</td>
                <td className={`num whitespace-nowrap ${p.over_hours ? "font-semibold text-amber-800" : ""}`}>
                  {p.over_hours == null ? "—" : fmtHours(p.over_hours)}
                </td>
                {money && <td className="num whitespace-nowrap">{p.amount == null ? "—" : fmtUah(p.amount)}</td>}
              </tr>
            ))}
          </tbody>
          {money && (
            <tfoot>
              <tr className="font-semibold">
                <td colSpan={5}>Разом{idle.final ? "" : " (поки відомо)"}</td>
                <td className="num whitespace-nowrap">{fmtHours(idle.over_hours)}</td>
                <td className="num whitespace-nowrap">{fmtUah(idle.amount ?? 0)}</td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      {idle.loading.shipper_fault_since && (
        <p className="mt-2 text-[12px] text-amber-800">
          Відправник зафіксував затримку відвантаження {fmtDateTime(idle.loading.shipper_fault_since)}: простій на
          завантаженні з цього часу — з вини відправника.
        </p>
      )}
      <p className="mt-2 text-[11px] text-quiet">
        Час — з кроків рейсу: від прибуття до виїзду (на вивантаженні — до приймання). Понад норму рахуємо повними
        15 хвилинами.
        {paid && " Сума простою додається окремими рядками (завантаження й вивантаження) у рахунок на фрахт; у резерв оплати вона не входить і доплачується понад нього, без комісії платформи."}
        {" "}Не згодні з простоєм — відкрийте спір із причиною «Простій або запізнення».
      </p>
    </section>
  );
}
