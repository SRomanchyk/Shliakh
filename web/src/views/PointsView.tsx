"use client";

import { useMemo, useState } from "react";
import ExcelLink from "@/components/ExcelLink";
import MapView, { type MapMarker } from "@/components/MapView";
import PointForm from "@/components/PointForm";
import { ControlPanel, Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { CanDo, useSession } from "@/lib/session";
import type { Point } from "@/lib/types";

/** В-1 / О-1. Мої точки завантаження й вивантаження з картою. */
export default function PointsView() {
  const { company } = useSession();
  const { data, error, loading, reload } = useApi<Point[]>("points");
  // undefined — форма закрита; null — нова точка; Point — зміна наявної
  const [editing, setEditing] = useState<Point | null | undefined>(undefined);
  const canEdit = company.is_shipper || company.is_consignee;
  const markers = useMemo<MapMarker[]>(
    () =>
      (data ?? []).map((p) => ({
        lat: p.lat,
        lng: p.lng,
        label: `${p.name} (${p.use_display.toLowerCase()})`,
        kind: p.use === "unloading" ? "unloading" : "loading",
      })),
    [data],
  );

  return (
    <>
      <ControlPanel title="Мої точки">
        {data && data.length > 0 && <ExcelLink report="points" />}
        {canEdit && (
          <CanDo action="points">
            <button className="btn" onClick={() => setEditing(null)}>Додати точку</button>
          </CanDo>
        )}
      </ControlPanel>
      <Loading error={error} loading={loading && !data} />
      {data &&
        (data.length === 0 ? (
          <Empty>{canEdit ? "Точок ще немає. Додайте склад, елеватор чи тік, щоб замовники могли вибрати його в заявці." : "Точки ведуть вантажовідправник і вантажоодержувач."}</Empty>
        ) : (
          <div className="flex flex-col gap-3 p-3 sm:gap-4 sm:p-4">
            <MapView markers={markers} height={320} />
            {/* Телефон і планшет — картки точок */}
            <ul className="grid gap-2 sm:grid-cols-2 lg:hidden">
              {data.map((p) => (
                <li key={p.id} className="flex flex-col gap-1 rounded border border-line bg-white p-3">
                  <div className="flex items-start gap-2">
                    <div className="min-w-0 flex-1">
                      <span className="font-semibold">{p.name}</span>
                      {!p.is_active && <span className="badge ml-1 bg-neutral-200 text-neutral-600">не працює</span>}
                      <div className="text-[12px] text-quiet">{p.kind_display} · {p.use_display.toLowerCase()}</div>
                    </div>
                    {canEdit && (
                      <CanDo hide action="points">
                        <button className="btn-secondary shrink-0" onClick={() => setEditing(p)}>Змінити</button>
                      </CanDo>
                    )}
                  </div>
                  <div>
                    {p.address}
                    {p.entrance_note && <div className="text-[12px] text-quiet">{p.entrance_note}</div>}
                  </div>
                  <div className="flex flex-wrap gap-x-3 text-[12px]">
                    {p.hours && <span>{p.hours}</span>}
                    <span>рамп: {p.ramps}</span>
                    <span>ваги: {p.has_scales ? `є${p.scales_max_t ? `, до ${p.scales_max_t} т` : ""}` : "немає"}</span>
                    {p.queue_required && <span>запис у чергу обов’язковий</span>}
                  </div>
                  {(p.contact_name || p.contact_phone) && (
                    <div className="text-[12px]">
                      {p.contact_name}
                      {p.contact_phone && <> · <a href={`tel:${p.contact_phone}`}>{p.contact_phone}</a></>}
                    </div>
                  )}
                </li>
              ))}
            </ul>
            <div className="hidden overflow-x-auto rounded border border-line lg:block">
              <table className="list min-w-[1000px]">
                <thead>
                  <tr>
                    <th>Назва</th><th>Тип</th><th>Призначення</th><th>Адреса</th><th>Години роботи</th>
                    <th className="num">Рамп</th><th>Ваги</th><th>Контакт</th><th>Черга</th>{canEdit && <th />}
                  </tr>
                </thead>
                <tbody>
                  {data.map((p) => (
                    <tr key={p.id}>
                      <td className="font-semibold">
                        {p.name}
                        {!p.is_active && <span className="badge ml-1 bg-neutral-200 text-neutral-600">не працює</span>}
                      </td>
                      <td>{p.kind_display}</td>
                      <td>{p.use_display}</td>
                      <td>
                        {p.address}
                        {p.entrance_note && <div className="text-[12px] text-quiet">{p.entrance_note}</div>}
                      </td>
                      <td>{p.hours}</td>
                      <td className="num">{p.ramps}</td>
                      <td>{p.has_scales ? `є${p.scales_max_t ? `, до ${p.scales_max_t} т` : ""}` : "немає"}</td>
                      <td className="whitespace-nowrap">{p.contact_name}<div className="text-[12px] text-quiet">{p.contact_phone}</div></td>
                      <td>{p.queue_required ? "запис обов’язковий" : "—"}</td>
                      {canEdit && (
                        <td>
                          <CanDo hide action="points">
                            <button className="btn-secondary h-6 px-2 text-[12px] pointer-coarse:h-9 pointer-coarse:px-3" onClick={() => setEditing(p)}>Змінити</button>
                          </CanDo>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))}
      {editing !== undefined && (
        <PointForm item={editing ?? undefined} company={company} onClose={() => setEditing(undefined)}
          onSaved={() => { setEditing(undefined); reload(); }} />
      )}
    </>
  );
}
