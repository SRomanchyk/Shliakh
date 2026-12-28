"use client";

import { useMemo, useState } from "react";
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
        {canEdit && (
          <CanDo>
            <button className="btn" onClick={() => setEditing(null)}>Додати точку</button>
          </CanDo>
        )}
      </ControlPanel>
      <Loading error={error} loading={loading && !data} />
      {data &&
        (data.length === 0 ? (
          <Empty>{canEdit ? "Точок ще немає. Додайте склад, елеватор чи тік, щоб замовники могли вибрати його в заявці." : "Точки ведуть вантажовідправник і вантажоодержувач."}</Empty>
        ) : (
          <div className="flex flex-col gap-4 p-4">
            <MapView markers={markers} height={320} />
            <div className="overflow-x-auto rounded border border-line">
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
                          <CanDo hide>
                            <button className="btn-secondary h-6 px-2 text-[12px]" onClick={() => setEditing(p)}>Змінити</button>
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
