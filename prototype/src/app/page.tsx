import Sidebar from "@/components/Sidebar";
import TripsTable from "@/components/TripsTable";
import { formatUah, trips } from "@/data/demo";

export default function MyTripsPage() {
  const active = trips.filter((t) => t.status !== "Доставлено");
  const onRoad = trips.filter((t) => t.status === "В дорозі").length;
  const waiting = trips.filter((t) => t.status === "Очікує пропозицій" || t.status === "Підпис договору").length;
  const reserved = active
    .filter((t) => t.status === "Завантаження" || t.status === "В дорозі")
    .reduce((sum, t) => sum + t.freightUah, 0);

  const stats = [
    { label: "Активні рейси", value: String(active.length) },
    { label: "В дорозі зараз", value: String(onRoad) },
    { label: "Потребують вашої дії", value: String(waiting) },
    { label: "Зарезервовано до доставки", value: formatUah(reserved) },
  ];

  return (
    <div className="flex min-h-screen flex-col bg-neutral-50 text-neutral-900 md:flex-row">
      <Sidebar active="Мої рейси" />
      <main className="min-w-0 flex-1 px-5 py-8 md:px-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-700">Кабінет замовника</p>
            <h1 className="mt-1 text-3xl font-extrabold tracking-tight md:text-4xl">Мої рейси</h1>
          </div>
          <span
            aria-disabled="true"
            title="Екран «Нова заявка» буде наступним кроком"
            className="inline-flex min-h-11 cursor-not-allowed items-center gap-2 rounded-full bg-teal-400 px-5 font-semibold text-neutral-900 opacity-60"
          >
            + Нова заявка
          </span>
        </div>

        <dl className="mt-8 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {stats.map((s) => (
            <div key={s.label} className="rounded-2xl border border-neutral-200 bg-white p-5">
              <dt className="text-sm text-neutral-600">{s.label}</dt>
              <dd className="mt-1 text-3xl font-bold tracking-tight">{s.value}</dd>
            </div>
          ))}
        </dl>

        <TripsTable trips={trips} />
      </main>
    </div>
  );
}
