"use client";

import { useMemo, useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import MapView, { type MapMarker } from "@/components/MapView";
import { MapsLink, VerifiedBadge } from "@/components/PointBits";
import { ClaimDialog, CorrectionsDialog, SuggestDialog } from "@/components/PointDialogs";
import PointForm from "@/components/PointForm";
import { ControlPanel, Empty, Loading } from "@/components/ui";
import { api, ApiError, useApi, useDebounced, withParams } from "@/lib/api";
import { CanDo, useSession } from "@/lib/session";
import type { Point, Territory } from "@/lib/types";

type Catalog = { count: number; limit: number; results: Point[] };
type Modal =
  | { kind: "form"; point?: Point }
  | { kind: "suggest" | "claim" | "corrections"; point: Point }
  | null;

const LINK_LABEL: Record<string, string> = {
  owner: "ваш склад", added: "ви додали", order: "з ваших замовлень", manual: "ви працюєте з цією точкою",
};

/** В-1 / О-1 (Д-1). Спільний довідник точок: «Мої точки» й пошук у довіднику, з картою. */
export default function PointsView() {
  const { company } = useSession();
  const canOwn = company.is_shipper || company.is_consignee;
  const [tab, setTab] = useState<"mine" | "catalog">("mine");
  const [modal, setModal] = useState<Modal>(null);
  const [problem, setProblem] = useState<string | null>(null);

  // Пошук у довіднику
  const [q, setQ] = useState("");
  const [oblast, setOblast] = useState("");
  const [use, setUse] = useState("");
  const [verified, setVerified] = useState(false);
  const query = useDebounced(q.trim(), 300);
  const oblasts = useApi<Territory[]>(tab === "catalog" ? "territories" : null);

  const mine = useApi<Point[]>("points");
  const catalog = useApi<Catalog>(
    tab === "catalog" ? withParams("points/catalog", { q: query, oblast, use, verified: verified ? "1" : "" }) : null,
  );
  const list = tab === "mine" ? mine.data : catalog.data?.results;
  const markers = useMemo<MapMarker[]>(
    () => (list ?? []).map((p) => ({
      lat: p.lat, lng: p.lng, label: `${p.name} (${p.use_display.toLowerCase()})`,
      kind: p.use === "unloading" ? "unloading" : "loading",
    })),
    [list],
  );

  function reloadAll() {
    mine.reload();
    catalog.reload();
  }

  async function act(path: string) {
    setProblem(null);
    try {
      await api(path, { method: "POST", body: {} });
      reloadAll();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
    }
  }

  async function useExisting(id: number) {
    setModal(null);
    await act(`points/${id}/link`);
    setTab("mine");
  }

  const closeAndReload = () => { setModal(null); reloadAll(); };
  const loading = tab === "mine" ? mine.loading && !mine.data : catalog.loading && !catalog.data;
  const error = tab === "mine" ? mine.error : catalog.error;

  return (
    <>
      <ControlPanel title="Точки">
        {mine.data && mine.data.length > 0 && <ExcelLink report="points" />}
        {canOwn && (
          <CanDo action="points">
            <button className="btn" onClick={() => setModal({ kind: "form" })}>Додати точку</button>
          </CanDo>
        )}
      </ControlPanel>
      <div className="flex gap-1 border-b border-line px-3 pt-2 sm:px-4">
        {([["mine", "Мої точки"], ["catalog", "Довідник точок"]] as const).map(([k, label]) => (
          <button key={k} className={`-mb-px border-b-2 px-3 py-1.5 ${tab === k ? "border-plum font-semibold text-plum" : "border-transparent text-quiet"}`}
            onClick={() => setTab(k)}>
            {label}{k === "mine" && mine.data ? ` (${mine.data.length})` : ""}
          </button>
        ))}
      </div>

      {tab === "catalog" && (
        <div className="flex flex-wrap items-center gap-2 px-3 pt-3 sm:px-4">
          <input className="field w-64" placeholder="Назва, адреса, населений пункт" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Пошук точки" />
          <select className="field" value={oblast} onChange={(e) => setOblast(e.target.value)} aria-label="Область">
            <option value="">Усі області</option>
            {oblasts.data?.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
          <select className="field" value={use} onChange={(e) => setUse(e.target.value)} aria-label="Призначення">
            <option value="">Завантаження й вивантаження</option>
            <option value="loading">Де завантажують</option>
            <option value="unloading">Де вивантажують</option>
          </select>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={verified} onChange={(e) => setVerified(e.target.checked)} /> лише перевірені
          </label>
          {catalog.data && catalog.data.count > catalog.data.limit && (
            <span className="text-[12px] text-quiet">Показано {catalog.data.limit} з {catalog.data.count} — уточніть пошук</span>
          )}
        </div>
      )}

      {problem && <p role="alert" className="mx-3 mt-3 rounded border border-red-200 bg-red-50 px-3 py-2 text-red-800 sm:mx-4">{problem}</p>}
      <Loading error={error} loading={loading} />
      {list && (list.length === 0 ? (
        <Empty>
          {tab === "mine"
            ? canOwn
              ? "Точок ще немає. Знайдіть свій склад у «Довіднику точок» або додайте новий — замовники зможуть вибрати його в заявці."
              : "Тут з’являться точки з ваших замовлень. Шукайте склади й елеватори в «Довіднику точок»."
            : "Нічого не знайдено. Змініть пошук або додайте точку."}
        </Empty>
      ) : (
        <div className="flex flex-col gap-3 p-3 sm:gap-4 sm:p-4">
          <MapView markers={markers} height={320} />
          <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {list.map((p) => (
              <PointCard key={p.id} p={p} canOwn={canOwn}
                onEdit={() => setModal({ kind: "form", point: p })}
                onSuggest={() => setModal({ kind: "suggest", point: p })}
                onClaim={() => setModal({ kind: "claim", point: p })}
                onCorrections={() => setModal({ kind: "corrections", point: p })}
                onLink={() => act(`points/${p.id}/link`)}
                onUnlink={() => window.confirm(`Прибрати «${p.name}» зі своїх точок?`) && act(`points/${p.id}/unlink`)} />
            ))}
          </ul>
        </div>
      ))}

      {modal?.kind === "form" && (
        <PointForm item={modal.point} canOwn={canOwn} onClose={() => setModal(null)} onSaved={closeAndReload} onUseExisting={useExisting} />
      )}
      {modal?.kind === "suggest" && <SuggestDialog point={modal.point} onClose={() => setModal(null)} onDone={closeAndReload} />}
      {modal?.kind === "claim" && <ClaimDialog point={modal.point} onClose={() => setModal(null)} onDone={closeAndReload} />}
      {modal?.kind === "corrections" && <CorrectionsDialog point={modal.point} onClose={() => setModal(null)} onChanged={reloadAll} />}
    </>
  );
}

function PointCard({
  p, canOwn, onEdit, onSuggest, onClaim, onCorrections, onLink, onUnlink,
}: {
  p: Point; canOwn: boolean; onEdit: () => void; onSuggest: () => void; onClaim: () => void; onCorrections: () => void;
  onLink: () => void; onUnlink: () => void;
}) {
  const small = "btn-secondary h-7 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3";
  return (
    <li className="flex flex-col gap-1 rounded border border-line bg-white p-3">
      <div className="min-w-0">
        <span className="font-semibold">{p.name}</span>{" "}
        <VerifiedBadge verified={p.verified} />
        {!p.is_active && <span className="badge ml-1 bg-neutral-200 text-neutral-600">не працює</span>}
        <div className="text-[12px] text-quiet">
          {p.kind_display} · {p.use_display.toLowerCase()}
          {p.my_link && ` · ${LINK_LABEL[p.my_link] ?? ""}`}
        </div>
      </div>
      <div>
        {p.address}
        {!p.settlement && <span className="badge ml-1 bg-amber-100 text-amber-900" title="Оберіть населений пункт за КАТОТТГ">адресу не уточнено</span>}
      </div>
      {p.entrance_note && <div className="whitespace-pre-line text-[12px] text-neutral-700">{p.entrance_note}</div>}
      <div className="flex flex-wrap gap-x-3 text-[12px]">
        {p.hours && <span>{p.hours}</span>}
        <span>ваги: {p.has_scales ? `є${p.scales_max_t ? `, до ${p.scales_max_t} т` : ""}` : "немає"}</span>
      </div>
      {/* два потоки черги: графік і черга приймання й відвантаження — окремо */}
      {(["unloading", "loading"] as const).map((side) => {
        const f = p.flows?.[side];
        if (!f?.enabled) return null;
        return (
          <div key={side} className="text-[12px]">
            <span className="font-semibold">{f.title}:</span> {f.hours}
            {f.queue_mode !== "none" && ` · ${f.queue_mode_display.toLowerCase()}`}
            {f.throughput_per_hour && ` · ${f.throughput_per_hour} маш./год`}
            {f.queue_mode === "slots" && f.queue_required && " · запис обов’язковий"}
            {f.paused && <span className="text-amber-800"> · зупинено: {f.pause_reason}</span>}
          </div>
        );
      })}
      {(p.contact_name || p.contact_phone) && (
        <div className="text-[12px]">
          {p.contact_name}
          {p.contact_phone && <> · <a href={`tel:${p.contact_phone}`}>{p.contact_phone}</a></>}
        </div>
      )}
      <div className="text-[12px] text-quiet">
        Власник складу: {p.is_owner ? "ваша компанія" : p.owner_name || "не вказаний"}
        {p.my_claim && ` · ваша заявка «Це мій склад»: ${p.my_claim.status_display.toLowerCase()}`}
        {p.my_claim?.decision_note && ` (${p.my_claim.decision_note})`}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2">
        <MapsLink lat={p.lat} lng={p.lng} />
        {p.can_edit && (
          <CanDo hide action="points"><button className={small} onClick={onEdit}>Змінити</button></CanDo>
        )}
        {!p.can_edit && <button className={small} onClick={onSuggest}>Запропонувати виправлення</button>}
        {!!p.open_corrections && <button className={small} onClick={onCorrections}>Пропозиції ({p.open_corrections})</button>}
        {canOwn && !p.is_owner && p.my_claim?.status !== "pending" && (
          <CanDo hide action="points"><button className={small} onClick={onClaim}>Це мій склад</button></CanDo>
        )}
        {!p.is_mine && (
          <CanDo hide action="points"><button className={small} onClick={onLink}>Додати до моїх</button></CanDo>
        )}
        {p.my_link === "manual" && !p.is_owner && (
          <CanDo hide action="points"><button className={small} onClick={onUnlink}>Прибрати з моїх</button></CanDo>
        )}
      </div>
    </li>
  );
}
