"use client";

import { useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import { DocReviewNote, FleetComplaintsPanel } from "@/components/FleetDocs";
import { DriverForm, LinkForm, TractorForm, TrailerForm } from "@/components/FleetForms";
import { ControlPanel, Empty, Loading } from "@/components/ui";
import Until from "@/components/Until";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";
import { CanDo, useSession } from "@/lib/session";
import { useAction } from "@/lib/useAction";
import type { CarrierFleetDocs, Driver, DriverAssignment, Tractor, Trailer, TrailerCoupling } from "@/lib/types";

type Tab = "tractors" | "trailers" | "drivers" | "links";

/** Що відкрито у вікні форми: новий запис (без item) або зміна наявного. */
type Editing =
  | { kind: "tractors"; item?: Tractor }
  | { kind: "trailers"; item?: Trailer }
  | { kind: "drivers"; item?: Driver }
  | { kind: "driver-assignments"; item?: DriverAssignment }
  | { kind: "trailer-couplings"; item?: TrailerCoupling };

const EditBtn = ({ onClick }: { onClick: () => void }) => (
  <CanDo hide action="fleet">
    <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" onClick={onClick}>Змінити</button>
  </CanDo>
);

const Scan = ({ has }: { has: boolean }) =>
  has ? <span className="text-teal-dark">скан є</span> : <span className="text-amber-800">немає скану</span>;

const Inactive = ({ on, archived }: { on: boolean; archived?: string | null }) =>
  archived ? <span className="badge ml-1 bg-neutral-200 text-neutral-600" title="Оператор архівував запис після продажу: історія рейсів лишається">архів (продано)</span>
    : on ? null : <span className="badge ml-1 bg-neutral-200 text-neutral-600">не в роботі</span>;

function Period({ from, to }: { from: string; to: string | null }) {
  return (
    <span className="whitespace-nowrap">
      з {fmtDate(from)} {to ? `по ${fmtDate(to)}` : <span className="text-teal-dark">— діє досі</span>}
    </span>
  );
}

/** Запрошення водія на мобільну сторінку: посилання показуємо один раз. */
function DriverApp({ d, onChange }: { d: Driver; onChange: () => void }) {
  const [link, setLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const revoke = useAction(() => { setLink(null); onChange(); });
  // Щойно видане посилання діє одразу, навіть поки список водіїв перечитується
  const active = !!link || !!d.app_access?.active;

  async function invite() {
    if (active && !window.confirm(`Створити нове посилання для ${d.full_name}? Старе перестане діяти.`)) return;
    setProblem(null);
    try {
      const r = await api<{ path: string }>(`drivers/${d.id}/invite`, { method: "POST" });
      setLink(`${window.location.origin}${r.path}`);
      onChange();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
    }
  }

  return (
    <div className="flex flex-col gap-1">
      <div className="text-[12px]">
        {link ? (
          <span className="text-teal-dark">запрошено щойно · ще не заходив</span>
        ) : !d.app_access ? (
          <span className="text-quiet">не запрошено</span>
        ) : d.app_access.active ? (
          <span className="text-teal-dark">
            запрошено {fmtDate(d.app_access.created_at.slice(0, 10), false)}
            {d.app_access.last_seen_at ? ` · заходив ${fmtDateTime(d.app_access.last_seen_at)}` : " · ще не заходив"}
          </span>
        ) : (
          <span className="text-quiet">посилання відкликано</span>
        )}
      </div>
      <CanDo hide action="trips">
        <div className="flex gap-2">
          <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" onClick={invite} disabled={!d.is_active}>
            {active ? "Нове посилання" : "Запросити"}
          </button>
          {active && (
            <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" disabled={revoke.busy}
              onClick={() => window.confirm(`Відкликати доступ ${d.full_name}?`) && revoke.run(`drivers/${d.id}/revoke`)}>
              Відкликати
            </button>
          )}
        </div>
      </CanDo>
      {link && (
        <div className="rounded border border-teal bg-teal-light p-2 text-[12px]">
          <div className="mb-1">Надішліть водію (Viber, SMS). Посилання показується лише зараз:</div>
          <div className="flex items-center gap-2">
            <input className="field h-6 flex-1 text-[12px]" readOnly value={link} onFocus={(e) => e.target.select()} />
            <button className="btn h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" onClick={() => navigator.clipboard.writeText(link).then(() => setCopied(true))}>
              {copied ? "Скопійовано" : "Копіювати"}
            </button>
          </div>
        </div>
      )}
      {(problem || revoke.error) && <div className="text-[12px] text-red-700">{problem || revoke.error}</div>}
    </div>
  );
}

/** А-1 … А-4. Автопарк перевізника: лише свій (субпідрядників на платформі немає). */
export default function FleetView() {
  const { company } = useSession();
  const [tab, setTab] = useState<Tab>("tractors");
  const [editing, setEditing] = useState<Editing | null>(null);
  const tractors = useApi<Tractor[]>("tractors");
  const trailers = useApi<Trailer[]>("trailers");
  const drivers = useApi<Driver[]>("drivers");
  const assignments = useApi<DriverAssignment[]>("driver-assignments");
  const couplings = useApi<TrailerCoupling[]>("trailer-couplings");
  const docs = useApi<CarrierFleetDocs>("fleet-docs"); // документи ТЗ: позначки й скарги

  const tabs: { key: Tab; label: string; count?: number }[] = [
    { key: "tractors", label: "Тягачі", count: tractors.data?.length },
    { key: "trailers", label: "Причепи", count: trailers.data?.length },
    { key: "drivers", label: "Водії", count: drivers.data?.length },
    { key: "links", label: "Прив’язки з періодами" },
  ];
  const sortByFrom = <T extends { date_from: string }>(rows: T[]) => [...rows].sort((a, b) => b.date_from.localeCompare(a.date_from));

  /** Після збереження: закрити форму й оновити списки, яких це стосується. */
  function saved() {
    const kind = editing?.kind;
    setEditing(null);
    docs.reload();
    if (kind === "tractors") tractors.reload();
    if (kind === "trailers") trailers.reload();
    if (kind === "drivers") drivers.reload();
    if (kind === "driver-assignments") assignments.reload();
    if (kind === "trailer-couplings") couplings.reload();
    if (kind === "driver-assignments" || kind === "trailer-couplings") tractors.reload(); // «водій/причіп сьогодні»
    if (kind === "tractors" || kind === "trailers" || kind === "drivers") {
      // виведення з роботи закриває прив'язки на сервері
      assignments.reload();
      couplings.reload();
      if (kind !== "tractors") tractors.reload();
    }
  }
  const close = () => setEditing(null);
  const addLabel: Record<Exclude<Tab, "links">, string> = { tractors: "Додати тягач", trailers: "Додати причіп", drivers: "Додати водія" };

  if (!company.is_carrier) {
    return <p className="p-4 text-quiet">Автопарк ведуть лише компанії з роллю «перевізник».</p>;
  }

  return (
    <>
      <ControlPanel title="Автопарк">
        {/* Excel — увесь автопарк на п'яти аркушах; CSV — лише відкрита вкладка */}
        <ExcelLink report="fleet" csvSheet={tab === "links" ? "assignments" : tab} />
        <CanDo action="fleet">
          {tab === "links" ? (
            <>
              <button className="btn" onClick={() => setEditing({ kind: "driver-assignments" })}>Водія на тягач</button>
              <button className="btn" onClick={() => setEditing({ kind: "trailer-couplings" })}>Причіп до тягача</button>
            </>
          ) : (
            <button className="btn" onClick={() => setEditing({ kind: tab })}>{addLabel[tab]}</button>
          )}
        </CanDo>
      </ControlPanel>
      <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="tablist">
        {tabs.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => setTab(t.key)}
            className={`-mb-px shrink-0 border-b-2 px-3 whitespace-nowrap pointer-coarse:py-2.5 py-1.5 text-[13px] ${tab === t.key ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
          >
            {t.label} {t.count != null && <span className="text-quiet">{t.count}</span>}
          </button>
        ))}
      </div>

      {docs.data && <FleetComplaintsPanel items={docs.data.complaints} onDone={docs.reload} />}

      {tab === "tractors" &&
        (tractors.data ? (
          tractors.data.length ? (
            <div className="overflow-x-auto">
              <table className="list min-w-[1000px]">
                <thead>
                  <tr>
                    <th>Держномер</th><th>Марка й модель</th><th>Рік</th><th>VIN</th><th>Свідоцтво ТЗ</th>
                    <th>Право</th><th>Діє до</th><th>Водій сьогодні</th><th>Причіп сьогодні</th><th />
                  </tr>
                </thead>
                <tbody>
                  {tractors.data.map((v) => (
                    <tr key={v.id}>
                      <td className="font-semibold whitespace-nowrap">{v.plate}<Inactive on={v.is_active} archived={v.archived_at} /><DocReviewNote r={docs.data?.tractors[v.id]} /></td>
                      <td>{v.make_model}</td>
                      <td>{v.year ?? "—"}</td>
                      <td className="text-[12px] tabular-nums">{v.vin}</td>
                      <td>{v.reg_cert_number}<div className="text-[12px]"><Scan has={v.has_reg_cert_scan} /></div></td>
                      <td>{v.ownership_display}{v.ownership_doc && <div className="text-[12px] text-quiet">{v.ownership_doc}</div>}</td>
                      <td><Until date={v.ownership_valid_to} /></td>
                      <td>{v.driver_today?.name ?? <span className="text-amber-800">не призначено</span>}</td>
                      <td>{v.trailer_today ? `${v.trailer_today.plate}, ${v.trailer_today.body.toLowerCase()}` : <span className="text-quiet">без причепа</span>}</td>
                      <td><EditBtn onClick={() => setEditing({ kind: "tractors", item: v })} /></td>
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
                    <th className="num">Об’єм</th><th>Свідоцтво ТЗ</th><th>Право</th><th>Діє до</th><th />
                  </tr>
                </thead>
                <tbody>
                  {trailers.data.map((v) => (
                    <tr key={v.id}>
                      <td className="font-semibold whitespace-nowrap">{v.plate}<Inactive on={v.is_active} archived={v.archived_at} /><DocReviewNote r={docs.data?.trailers[v.id]} /></td>
                      <td>{v.make_model}</td>
                      <td>{v.kind_display}</td>
                      <td>{v.body_display}</td>
                      <td className="num">{fmtNum(v.capacity_t, 2)} т</td>
                      <td className="num">{v.volume_m3 ? `${fmtNum(v.volume_m3, 1)} м³` : "—"}</td>
                      <td>{v.reg_cert_number}<div className="text-[12px]"><Scan has={v.has_reg_cert_scan} /></div></td>
                      <td>{v.ownership_display}</td>
                      <td><Until date={v.ownership_valid_to} /></td>
                      <td><EditBtn onClick={() => setEditing({ kind: "trailers", item: v })} /></td>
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
              <table className="list min-w-[1100px]">
                <thead>
                  <tr>
                    <th>ПІБ</th><th>Телефон</th><th>Посвідчення</th><th>Категорії</th><th>Посвідчення до</th><th>Медична довідка до</th><th>Застосунок водія</th><th />
                  </tr>
                </thead>
                <tbody>
                  {drivers.data.map((d) => (
                    <tr key={d.id}>
                      <td className="font-semibold">{d.full_name}<Inactive on={d.is_active} /><DocReviewNote r={docs.data?.drivers[d.id]} /></td>
                      <td className="whitespace-nowrap">{d.phone}</td>
                      <td>{d.license_number}<div className="text-[12px]"><Scan has={d.has_license_scan} /></div></td>
                      <td>{d.categories.join(", ")}</td>
                      <td><Until date={d.license_valid_to} /></td>
                      <td><Until date={d.medical_valid_to} /></td>
                      <td className="w-80"><DriverApp d={d} onChange={drivers.reload} /></td>
                      <td><EditBtn onClick={() => setEditing({ kind: "drivers", item: d })} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty>Водіїв ще немає.</Empty>
        ) : <Loading error={drivers.error} loading />)}

      {tab === "links" && (
        <div className="grid gap-3 p-3 sm:gap-4 sm:p-4 lg:grid-cols-2">
          <section className="sheet p-0">
            <h2 className="border-b border-line px-3 py-2 text-[13px] font-semibold text-plum">Водій ↔ тягач</h2>
            {assignments.data ? (
              <div className="overflow-x-auto">
              <table className="list min-w-[420px]">
                <thead><tr><th>Тягач</th><th>Водій</th><th>Період</th><th /></tr></thead>
                <tbody>
                  {sortByFrom(assignments.data).map((a) => (
                    <tr key={a.id}>
                      <td className="font-semibold">{a.tractor_plate}</td>
                      <td>{a.driver_name}{a.note && <div className="text-[12px] text-quiet">{a.note}</div>}</td>
                      <td><Period from={a.date_from} to={a.date_to} /></td>
                      <td><EditBtn onClick={() => setEditing({ kind: "driver-assignments", item: a })} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            ) : <Loading error={assignments.error} loading />}
          </section>
          <section className="sheet p-0">
            <h2 className="border-b border-line px-3 py-2 text-[13px] font-semibold text-plum">Причіп ↔ тягач</h2>
            {couplings.data ? (
              <div className="overflow-x-auto">
              <table className="list min-w-[420px]">
                <thead><tr><th>Тягач</th><th>Причіп</th><th>Період</th><th /></tr></thead>
                <tbody>
                  {sortByFrom(couplings.data).map((c) => (
                    <tr key={c.id}>
                      <td className="font-semibold">{c.tractor_plate}</td>
                      <td>{c.trailer_plate}{c.note && <div className="text-[12px] text-quiet">{c.note}</div>}</td>
                      <td><Period from={c.date_from} to={c.date_to} /></td>
                      <td><EditBtn onClick={() => setEditing({ kind: "trailer-couplings", item: c })} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            ) : <Loading error={couplings.error} loading />}
          </section>
        </div>
      )}

      {editing?.kind === "tractors" && <TractorForm item={editing.item} carrierId={company.id} onClose={close} onSaved={saved} />}
      {editing?.kind === "trailers" && <TrailerForm item={editing.item} carrierId={company.id} onClose={close} onSaved={saved} />}
      {editing?.kind === "drivers" && <DriverForm item={editing.item} carrierId={company.id} onClose={close} onSaved={saved} />}
      {editing?.kind === "driver-assignments" && (
        <LinkForm kind="driver-assignments" item={editing.item} tractors={tractors.data ?? []} onClose={close} onSaved={saved}
          others={(drivers.data ?? []).filter((d) => d.is_active).map((d) => ({ value: String(d.id), label: `${d.full_name} (${d.categories.join(", ")})` }))} />
      )}
      {editing?.kind === "trailer-couplings" && (
        <LinkForm kind="trailer-couplings" item={editing.item} tractors={tractors.data ?? []} onClose={close} onSaved={saved}
          others={(trailers.data ?? []).filter((t) => t.is_active).map((t) => ({ value: String(t.id), label: `${t.plate} ${t.body_display.toLowerCase()}, ${fmtNum(t.capacity_t, 2)} т` }))} />
      )}
    </>
  );
}
