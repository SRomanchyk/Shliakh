"use client";

import Link from "next/link";
import { Badge, Empty } from "./ui";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";
import type { Trip } from "@/lib/types";

/** Список рейсів (ТТН). Колонку замовлення ховаємо всередині картки замовлення. */
export default function TripsTable({ trips, showOrder = true }: { trips: Trip[]; showOrder?: boolean }) {
  if (trips.length === 0) return <Empty>Рейсів поки немає.</Empty>;
  return (
    <div className="overflow-x-auto">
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
              <td>{t.carrier.title}</td>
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
              <td><Badge code={t.status}>{t.status_display}</Badge></td>
              <td className="whitespace-nowrap">
                {t.delivered_at ? (
                  <span className="text-quiet">{fmtDateTime(t.delivered_at)}</span>
                ) : t.eta ? (
                  <span title="Очікуваний час прибуття">≈ {fmtDateTime(t.eta)}</span>
                ) : (
                  "—"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
