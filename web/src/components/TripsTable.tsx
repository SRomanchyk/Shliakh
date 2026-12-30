"use client";

import Link from "next/link";
import { Badge, Empty } from "./ui";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";
import type { Trip } from "@/lib/types";

/** Є запит на зміну рейсу, що чекає відповіді (заміна машини чи водія, скасування). */
function ChangeBadge({ t }: { t: Trip }) {
  if (!t.pending_changes) return null;
  return <span className="badge bg-amber-100 text-amber-900" title="Запит на зміну рейсу чекає відповіді">запит на зміну</span>;
}

/** Час прибуття: фактичний, якщо доставлено, інакше очікуваний; під час інциденту — призупинено. */
function Arrival({ t }: { t: Trip }) {
  if (t.delivered_at) return <span className="text-quiet">{fmtDateTime(t.delivered_at)}</span>;
  if (t.incident) return <span className="text-red-700" title={t.incident.note}>інцидент з {fmtDateTime(t.incident.since)}</span>;
  if (t.eta) return <span title="Очікуваний час прибуття">≈ {fmtDateTime(t.eta)}</span>;
  return <>—</>;
}

/** Статус і позначки, що не зупиняють рейс: відкриті спори й інцидент (рішення 29.12.2026). */
function StatusFlags({ t }: { t: Trip }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Badge code={t.status}>{t.status_display}</Badge>
      {t.disputes_open > 0 && (
        <span className="rounded bg-red-100 px-1.5 py-0.5 text-[11px] font-semibold text-red-800" title="Відкриті спори: рейс іде далі">
          спір{t.disputes_open > 1 ? ` ×${t.disputes_open}` : ""}
        </span>
      )}
      {t.incident && (
        <span className="rounded bg-red-600 px-1.5 py-0.5 text-[11px] font-semibold text-white" title={t.incident.note}>
          інцидент
        </span>
      )}
    </span>
  );
}

/** Телефон і планшет: рейс — картка; головне (ТТН, статус, машина, прибуття) видно без прокрутки. */
function TripCards({ trips, showOrder }: { trips: Trip[]; showOrder: boolean }) {
  return (
    <ul className="grid gap-2 p-2 sm:grid-cols-2 sm:p-3 lg:hidden">
      {trips.map((t) => (
        <li key={t.id} className="flex flex-col gap-1 rounded border border-line bg-white p-3">
          <div className="flex items-center gap-2">
            <Link href={`/cabinet/trips/${t.id}`} className="-my-2 py-2 text-[15px] font-semibold">
              {t.ttn_number}
            </Link>
            <span className="text-[12px] text-quiet">{fmtDate(t.date, false)}</span>
            <span className="ml-auto flex gap-1"><ChangeBadge t={t} /><StatusFlags t={t} /></span>
          </div>
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="font-semibold whitespace-nowrap">{t.tractor.plate}</span>
            {t.trailer && <span className="whitespace-nowrap text-quiet">+ {t.trailer.plate}</span>}
            <span className="ml-auto text-right whitespace-nowrap">
              <span className="text-[12px] text-quiet">прибуття </span>
              <Arrival t={t} />
            </span>
          </div>
          {t.driver && (
            <div className="text-[12px]">
              {t.driver.name}
              {t.driver.phone && (
                <> · <a href={`tel:${t.driver.phone}`} className="whitespace-nowrap">{t.driver.phone}</a></>
              )}
            </div>
          )}
          {showOrder && (
            <div className="text-[12px] text-quiet">
              <Link href={`/cabinet/orders/${t.order.id}`}>№{t.order.number}</Link> · {t.order.from} → {t.order.to}
            </div>
          )}
          <div className="flex flex-wrap gap-x-3 text-[12px] text-quiet">
            <span>{t.carrier.title}{t.own_fleet && " · свій транспорт"}</span>
            <span className="ml-auto tabular-nums">
              план {fmtNum(t.planned_t, 3)} · завант. {fmtNum(t.loaded_t, 3)} · вивант. {fmtNum(t.unloaded_t, 3)} т
            </span>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Список рейсів (ТТН). Колонку замовлення ховаємо всередині картки замовлення. */
export default function TripsTable({ trips, showOrder = true }: { trips: Trip[]; showOrder?: boolean }) {
  if (trips.length === 0) return <Empty>Рейсів поки немає.</Empty>;
  return (
    <>
    <TripCards trips={trips} showOrder={showOrder} />
    <div className="hidden overflow-x-auto lg:block">
      <table className="list min-w-[900px]">
        <thead>
          <tr>
            <th>ТТН</th>
            <th>Дата</th>
            {showOrder && <th>Замовлення</th>}
            <th>Перевізник</th>
            <th>Тягач / причіп</th>
            <th>Водій</th>
            <th className="num">План, т</th>
            <th className="num">Завант., т</th>
            <th className="num">Вивант., т</th>
            <th>Статус</th>
            <th>Прибуття</th>
          </tr>
        </thead>
        <tbody>
          {trips.map((t) => (
            <tr key={t.id}>
              <td className="font-semibold whitespace-nowrap">
                <Link href={`/cabinet/trips/${t.id}`}>{t.ttn_number}</Link>
              </td>
              <td className="whitespace-nowrap">{fmtDate(t.date, false)}</td>
              {showOrder && (
                <td>
                  <Link href={`/cabinet/orders/${t.order.id}`}>№{t.order.number}</Link>
                  <div className="text-[12px] text-quiet">{t.order.from} → {t.order.to}</div>
                </td>
              )}
              <td>
                {t.carrier.title}
                {/* власний транспорт замовника */}
                {t.own_fleet && <div className="text-[12px] text-quiet">свій транспорт</div>}
              </td>
              <td className="whitespace-nowrap">
                {t.tractor.plate}
                {t.trailer && <span className="text-quiet"> + {t.trailer.plate}</span>}
              </td>
              <td>
                {t.driver?.name ?? "—"}
                {t.driver?.phone && <div className="text-[12px] text-quiet">{t.driver.phone}</div>}
              </td>
              <td className="num">{fmtNum(t.planned_t, 3)}</td>
              <td className="num">{fmtNum(t.loaded_t, 3)}</td>
              <td className="num">{fmtNum(t.unloaded_t, 3)}</td>
              <td><StatusFlags t={t} /> <ChangeBadge t={t} /></td>
              <td className="whitespace-nowrap">
                <Arrival t={t} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    </>
  );
}
