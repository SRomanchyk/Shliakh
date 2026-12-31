"use client";

import Link from "next/link";
import ExcelLink from "@/components/ExcelLink";
import { Badge, Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { fmtDate, fmtNum, fmtUah } from "@/lib/format";
import type { PlatformActList } from "@/lib/types";

/** Акти наданих послуг платформи за місяць — у «Фінансах» замовника (для бухгалтерії).
 *  Акт зводить рахунки на послуги платформи за рейсами місяця; рахунок за місяць — лише на рейси без резерву. */
export default function PlatformActs() {
  const { data, error, loading } = useApi<PlatformActList>("platform-acts");
  if (!data) return <Loading error={error} loading={loading} />;
  const acts = data.results;

  return (
    <section className="sheet p-0">
      <div className="flex flex-wrap items-center gap-2 px-4 pt-3 pb-2">
        <h2 className="text-[13px] font-semibold text-plum">Акти послуг платформи за місяць</h2>
        <span className="ml-auto" />
        {acts.length > 0 && <ExcelLink report="platform_acts" label="Акти в Excel" />}
      </div>
      <p className="px-4 pb-2 text-[12px] text-quiet">
        Зведений акт за календарний місяць: усі доставлені рейси, тонни, ставка й сума плати платформи (у т. ч. пільгові
        0 грн/т). Плата за рейси з резервом уже сплачена з резерву; на решту — рахунок за місяць. Акт підписує керівник
        або бухгалтер{data.accept_days > 0 ? `; без підпису й зауважень він вважається прийнятим через ${data.accept_days} дн.` : "."}
      </p>
      {acts.length ? (
        <div className="overflow-x-auto">
          <table className="list min-w-[860px]">
            <thead>
              <tr>
                <th>Місяць</th>
                <th>Акт</th>
                <th className="num">Рейсів</th>
                <th className="num">Тонн</th>
                <th className="num">Разом</th>
                <th className="num">Сплачено резервами</th>
                <th className="num">До сплати</th>
                <th>Стан</th>
              </tr>
            </thead>
            <tbody>
              {acts.map((a) => (
                <tr key={a.id}>
                  <td className="whitespace-nowrap capitalize">{a.period_title}</td>
                  <td className="whitespace-nowrap">
                    <Link href={`/cabinet/finance/acts/${a.id}`}>№ {a.number}</Link>
                    <div className="text-[11px] text-quiet">від {fmtDate(a.date)}</div>
                  </td>
                  <td className="num">{a.trips_count}</td>
                  <td className="num">{fmtNum(a.tonnes, 3)}</td>
                  <td className="num whitespace-nowrap">{fmtUah(a.total)}</td>
                  <td className="num whitespace-nowrap">{fmtUah(a.reserved_total)}</td>
                  <td className="num whitespace-nowrap">
                    {a.invoice_number ? (
                      <>
                        <Link href={`/cabinet/finance/acts/${a.id}/invoice`}>{fmtUah(a.due_total)}</Link>
                        <div className="text-[11px] text-quiet">
                          рахунок № {a.invoice_number}{a.invoice_paid_at ? ", оплачено" : ""}
                        </div>
                      </>
                    ) : (
                      <span className="text-quiet">—</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap">
                    <Badge code={a.state}>{a.state_display}</Badge>
                    {a.accept_deadline && (
                      <div className="text-[11px] text-quiet">прийнято мовчанням з {fmtDate(a.accept_deadline)}</div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>Акти з’являться після закриття місяця (з 1-го числа наступного), якщо в місяці були доставлені рейси.</Empty>
      )}
    </section>
  );
}
