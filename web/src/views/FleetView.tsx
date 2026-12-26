"use client";

import { useState } from "react";
import { ControlPanel, Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { daysUntil, fmtDate, fmtNum } from "@/lib/format";
import type { Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling } from "@/lib/types";

type Tab = "tractors" | "trailers" | "drivers" | "links";

/** Дата з попередженням: жовта — менше 30 днів, червона — прострочено. */
function Until({ date }: { date: string | null }) {
  if (!date) return <span className="text-quiet">—</span>;
  const d = daysUntil(date);
  const tone = d < 0 ? "text-red-700 font-semibold" : d <= 30 ? "text-amber-800 font-semibold" : "";
  const hint = d < 0 ? "прострочено" : d <= 30 ? `залишилось ${d} дн.` : undefined;
  return (
    <span className={tone} title={hint}>
      {fmtDate(date)}
      {hint && <span className="ml-1 text-[11px]">({hint})</span>}
    </span>
  );
}

const Scan = ({ has }: { has: boolean }) =>
  has ? <span className="text-teal-dark">скан є</span> : <span className="text-amber-800">немає скану</span>;

const Inactive = ({ on }: { on: boolean }) => (on ? null : <span className="badge ml-1 bg-neutral-200 text-neutral-600">не в роботі</span>);

function Period({ from, to }: { from: string; to: string | null }) {
  return (
    <span className="whitespace-nowrap">
      з {fmtDate(from)} {to ? `по ${fmtDate(to)}` : <span className="text-teal-dark">— діє досі</span>}
    </span>
  );
}

/** А-1 … А-4. Автопарк перевізника: лише свій (субпідрядників на платформі немає). */
export default function FleetView() {
  const [tab, setTab] = useState<Tab>("tractors");
  const tractors = useApi<Tractor[]>("tractors");
  const trailers = useApi<Trailer[]>("trailers");
  const drivers = useApi<Driver[]>("drivers");
  const assignments = useApi<DriverAssignment[]>("driver-assignments");
  const couplings = useApi<TrailerCoupling[]>("trailer-couplings");

  const tabs: { key: Tab; label: string; count?: number }[] = [
    { key: "tractors", label: "Тягачі", count: tractors.data?.length },
    { key: "trailers", label: "Причепи", count: trailers.data?.length },
    { key: "drivers", label: "Водії", count: drivers.data?.length },
    { key: "links", label: "Прив’язки з періодами" },
  ];
  const sortByFrom = <T extends { date_from: string }>(rows: T[]) => [...rows].sort((a, b) => b.date_from.localeCompare(a.date_from));

  return (
    <>
      <ControlPanel title="Автопарк">
        <button className="btn" disabled title="Наступний крок">Додати</button>
      </ControlPanel>
      <div className="flex gap-1 border-b border-line bg-white px-4" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => setTab(t.key)}
            className={`-mb-px border-b-2 px-3 py-1.5 text-[13px] ${tab === t.key ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {t.label} {t.count != null && <span className="text-quiet">{t.count}</span>}
          </button>
        ))}
      </div>

      {tab === "tractors" &&
        (tractors.data ? (
          tractors.data.length ? (
            <div className="overflow-x-auto">
              <table className="list min-w-[1000px]">
                <thead>
                  <tr>
                    <th>Держномер</th><th>Марка й модель</th><th>Рік</th><th>VIN</th><th>Свідоцтво ТЗ</th>
                    <th>Право</th><th>Діє до</th><th>Водій сьогодні</th><th>Причіп сьогодні</th>
                  </tr>
                </thead>
                <tbody>
                  {tractors.data.map((v) => (
                    <tr key={v.id}>
                      <td className="font-semibold whitespace-nowrap">{v.plate}<Inactive on={v.is_active} /></td>
                      <td>{v.make_model}</td>
                      <td>{v.year ?? "—"}</td>
                      <td className="text-[12px] tabular-nums">{v.vin}</td>
                      <td>{v.reg_cert_number}<div className="text-[12px]"><Scan has={v.has_reg_cert_scan} /></div></td>
                      <td>{v.ownership_display}{v.ownership_doc && <div className="text-[12px] text-quiet">{v.ownership_doc}</div>}</td>
                      <td><Until date={v.ownership_valid_to} /></td>
                      <td>{v.driver_today?.name ?? <span className="text-amber-800">не призначено</span>}</td>
                      <td>{v.trailer_today ? `${v.trailer_today.plate}, ${v.trailer_today.body.toLowerCase()}` : <span className="text-quiet">без причепа</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty>Тягачів ще немає.</Empty>
        ) : <Loading error={tractors.error} loading />)}

      {tab === "trailers" &&
        (trailers.data ? (
          trailers.data.length ? (
            <div className="overflow-x-auto">
              <table className="list min-w-[900px]">
                <thead>
                  <tr>
                    <th>Держномер</th><th>Марка й модель</th><th>Вид</th><th>Кузов</th><th className="num">Вантажопідйомність</th>
                    <th className="num">Об’єм</th><th>Свідоцтво ТЗ</th><th>Право</th><th>Діє до</th>
                  </tr>
                </thead>
                <tbody>
                  {trailers.data.map((v) => (
                    <tr key={v.id}>
                      <td className="font-semibold whitespace-nowrap">{v.plate}<Inactive on={v.is_active} /></td>
                      <td>{v.make_model}</td>
                      <td>{v.kind_display}</td>
                      <td>{v.body_display}</td>
                      <td className="num">{fmtNum(v.capacity_t, 2)} т</td>
                      <td className="num">{v.volume_m3 ? `${fmtNum(v.volume_m3, 1)} м³` : "—"}</td>
                      <td>{v.reg_cert_number}<div className="text-[12px]"><Scan has={v.has_reg_cert_scan} /></div></td>
                      <td>{v.ownership_display}</td>
                      <td><Until date={v.ownership_valid_to} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty>Причепів ще немає.</Empty>
        ) : <Loading error={trailers.error} loading />)}

      {tab === "drivers" &&
        (drivers.data ? (
          drivers.data.length ? (
            <div className="overflow-x-auto">
              <table className="list min-w-[800px]">
                <thead>
                  <tr>
                    <th>ПІБ</th><th>Телефон</th><th>Посвідчення</th><th>Категорії</th><th>Посвідчення до</th><th>Медична довідка до</th>
                  </tr>
                </thead>
                <tbody>
                  {drivers.data.map((d) => (
                    <tr key={d.id}>
                      <td className="font-semibold">{d.full_name}<Inactive on={d.is_active} /></td>
                      <td className="whitespace-nowrap">{d.phone}</td>
                      <td>{d.license_number}<div className="text-[12px]"><Scan has={d.has_license_scan} /></div></td>
                      <td>{d.categories.join(", ")}</td>
                      <td><Until date={d.license_valid_to} /></td>
                      <td><Until date={d.medical_valid_to} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty>Водіїв ще немає.</Empty>
        ) : <Loading error={drivers.error} loading />)}

      {tab === "links" && (
        <div className="grid gap-4 p-4 lg:grid-cols-2">
          <section className="sheet p-0">
            <h2 className="border-b border-line px-3 py-2 text-[13px] font-semibold text-plum">Водій ↔ тягач</h2>
            {assignments.data ? (
              <table className="list">
                <thead><tr><th>Тягач</th><th>Водій</th><th>Період</th></tr></thead>
                <tbody>
                  {sortByFrom(assignments.data).map((a) => (
                    <tr key={a.id}>
                      <td className="font-semibold">{a.tractor_plate}</td>
                      <td>{a.driver_name}{a.note && <div className="text-[12px] text-quiet">{a.note}</div>}</td>
                      <td><Period from={a.date_from} to={a.date_to} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <Loading error={assignments.error} loading />}
          </section>
          <section className="sheet p-0">
            <h2 className="border-b border-line px-3 py-2 text-[13px] font-semibold text-plum">Причіп ↔ тягач</h2>
            {couplings.data ? (
              <table className="list">
                <thead><tr><th>Тягач</th><th>Причіп</th><th>Період</th></tr></thead>
                <tbody>
                  {sortByFrom(couplings.data).map((c) => (
                    <tr key={c.id}>
                      <td className="font-semibold">{c.tractor_plate}</td>
                      <td>{c.trailer_plate}{c.note && <div className="text-[12px] text-quiet">{c.note}</div>}</td>
                      <td><Period from={c.date_from} to={c.date_to} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <Loading error={couplings.error} loading />}
          </section>
        </div>
      )}
    </>
  );
}
