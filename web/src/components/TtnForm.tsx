"use client";

import { TtnMarks } from "@/components/TripChanges";
import { fmtMinutes } from "@/components/IdleTime";
import { fmtDateTime, fmtNum } from "@/lib/format";
import type { Ttn, TripDetail } from "@/lib/types";

type TtnCompany = Ttn["carrier"];
import { tonsToWords, uahToWords } from "@/lib/words";

/** Друкована ТТН за формою № 1-ТН (Додаток 7 до Правил перевезень вантажів автомобільним транспортом в Україні,
 * пункт 11.1 глави 11; зразок — ТТН-2026.xlsx у корені проєкту). Лицьовий і зворотний бік — окремими аркушами A4. */

const MONTHS = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня",
  "листопада", "грудня"];

function formDate(iso: string) {
  const [y, m, d] = iso.slice(0, 10).split("-");
  return { day: d, month: MONTHS[Number(m) - 1], year: y };
}

const toNum = (v: string | number | null | undefined) => {
  if (v == null || v === "") return null;
  const x = typeof v === "number" ? v : Number(String(v).replace(/\s/g, "").replace(",", "."));
  return Number.isFinite(x) ? x : null;
};

const money = (v: number | null) => (v == null ? "" : v.toLocaleString("uk-UA", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

const party = (c: TtnCompany) => [c.name, c.code && `код ЄДРПОУ ${c.code}`, c.address].filter(Boolean).join(", ");

/** Значення на лінії з підписом-поясненням під нею, як у бланку. */
function Line({ value, caption, className = "" }: { value?: React.ReactNode; caption?: string; className?: string }) {
  return (
    <div className={`min-w-0 ${className}`}>
      <div className="min-h-[1.35em] border-b border-black px-1 leading-snug">{value || " "}</div>
      {caption && <div className="px-1 text-center text-[7.5px] leading-tight text-neutral-600">{caption}</div>}
    </div>
  );
}

/** Рядок бланка: назва поля ліворуч, лінія зі значенням праворуч. */
function Row({ label, value, caption }: { label: string; value?: React.ReactNode; caption?: string }) {
  return (
    <div className="mt-1.5 flex items-start gap-2">
      <div className="shrink-0 pt-px font-semibold">{label}</div>
      <Line value={value} caption={caption} className="flex-1" />
    </div>
  );
}

const CAP_PARTY = "(повне найменування, код згідно з ЄДРПОУ або податковий номер, місцезнаходження)";
const CAP_PERSON = "(прізвище, власне ім'я та по батькові (за наявності), посада, підпис)";

const cell = "border border-black px-1 py-0.5 align-top";

export default function TtnForm({ t }: { t: TripDetail }) {
  const ttn = t.ttn;
  const c = ttn.cargo;
  const d = formDate(ttn.date);
  const qty = toNum(c.quantity);
  const sumWithVat = toNum(c.sum);
  // хвиля 5: ставка із замовлення; «none» — без ПДВ (відправник не платник або так у замовленні)
  const noVat = c.vat_rate === "none";
  const vatPercent = noVat ? 0 : toNum(c.vat_percent) ?? 20;
  const priceNoVat = toNum(c.price_per_t) != null ? toNum(c.price_per_t)! / (1 + vatPercent / 100) : null;
  const vat = sumWithVat != null && !noVat ? sumWithVat - sumWithVat / (1 + vatPercent / 100) : null;
  const bulk = /навал/i.test(c.packaging);
  const idle = t.idle;
  const stay = (min: number | null | undefined) => (min ? fmtMinutes(min) : "");

  return (
    <div className="ttn-form text-[10px] leading-snug">
      {/* ---------------- Лицьовий бік ---------------- */}
      <section className="break-after-page">
        <div className="flex justify-between gap-4">
          <div className="text-[8px] text-neutral-500">
            Сформовано на платформі «Шлях» · {t.ttn_fixed ? "дані зафіксовано при виїзді" : "чернетка з поточних даних"}
            {t.platform_code && <> · код платформи {t.platform_code}</>}
          </div>
          <div className="w-[38%] text-[9px]">
            Додаток 7<br />до Правил перевезень вантажів автомобільним транспортом в Україні<br />(пункт 11.1 глави 11)
          </div>
        </div>

        <h1 className="mt-3 text-center text-[14px] font-bold tracking-wide">ТОВАРНО-ТРАНСПОРТНА НАКЛАДНА</h1>
        <p className="mt-1 text-center text-[11px]">
          № <b className="underline">{ttn.number}</b>&nbsp;&nbsp; «<span className="underline">{d.day}</span>»{" "}
          <span className="underline">{d.month}</span> {d.year} року
        </p>

        <div className="mt-2 flex items-start gap-4">
          <Row label="Місце складання" value={ttn.loading_point} />
          <div className="shrink-0 pt-1.5 text-[9px]">Форма № 1-ТН</div>
        </div>

        <div className="mt-1 grid grid-cols-[1fr_1fr_0.8fr] gap-3">
          <Row label="Автомобіль" value={ttn.vehicle.tractor} caption="(марка, модель, тип, реєстраційний номер)" />
          <Row label="Причіп/напівпричіп" value={ttn.vehicle.trailer} caption="(марка, модель, тип, реєстраційний номер)" />
          <Row label="Вид перевезень" value={ttn.vehicle.transport_kind} />
        </div>

        <Row label="Місце, де зберігається автомобіль*" value=""
          caption="(адреса місцезнаходження автомобільного перевізника, його структурного підрозділу або філії, де зберігається транспортний засіб)" />

        <div className="grid grid-cols-[1.6fr_1fr] gap-3">
          <Row label="Автомобільний перевізник" value={party(ttn.carrier)} caption={CAP_PARTY} />
          <Row label="Водій" value={[ttn.driver.name, ttn.driver.license && `посвідчення ${ttn.driver.license}`].filter(Boolean).join(", ")}
            caption="(прізвище, власне ім'я та по батькові (за наявності), номер посвідчення водія)" />
        </div>
        <Row label="Вантажовідправник" value={party(ttn.shipper)} caption={CAP_PARTY} />
        <Row label="Вантажоодержувач" value={party(ttn.consignee)} caption={CAP_PARTY} />

        <div className="grid grid-cols-2 gap-3">
          <Row label="Пункт навантаження" value={ttn.loading_point} caption="(місцезнаходження)" />
          <Row label="Пункт розвантаження" value={ttn.unloading_point} caption="(місцезнаходження)" />
        </div>

        <div className="grid grid-cols-[0.8fr_1.3fr_1.4fr] gap-3">
          <Row label="кількість місць" value={bulk ? "навалом" : ""} caption="(словами)" />
          <Row label="масою брутто, т" value={tonsToWords(c.quantity)} caption="(словами)" />
          <Row label="отримав водій/експедитор" value={ttn.driver.name} caption={CAP_PERSON} />
        </div>

        <Row label="Відомості про транспортний засіб" value=""
          caption="(автомобіль/автопоїзд/комбінований транспортний засіб; довжина, ширина, висота, м; загальна маса з вантажем, т)" />

        <div className="grid grid-cols-[1.7fr_0.8fr] gap-3">
          <Row label="Усього відпущено на загальну суму" value={uahToWords(sumWithVat)} caption="(словами, з урахуванням ПДВ)" />
          <Row label="у тому числі ПДВ" value={noVat ? "без ПДВ" : vat != null ? `${money(vat)} грн` : ""}
            caption={!noVat && vat != null ? `(ставка ${fmtNum(vatPercent, 0)} %)` : undefined} />
        </div>

        <Row label="Супровідні документи на вантаж" value={c.accompanying_docs} />
        {ttn.loading_hours && <Row label="Час завантаження" value={ttn.loading_hours} />}

        <p className="mt-4 text-[7.5px] text-neutral-600">
          * відомості заповнюються у випадках, передбачених Положенням про робочий час і час відпочинку водіїв колісних
          транспортних засобів, затвердженим наказом Міністерства транспорту та зв’язку України від 07 червня 2010 року № 340.
        </p>
      </section>

      {/* ---------------- Зворотний бік ---------------- */}
      <section className="mt-8 print:mt-0">
        <div className="text-right text-[9px]">Зворотний бік</div>
        <h2 className="mt-1 text-center text-[11px] font-bold">ВІДОМОСТІ ПРО ВАНТАЖ</h2>
        <table className="mt-1 w-full border-collapse text-center text-[8.5px]">
          <thead>
            <tr>
              {["№ з/п", "Найменування вантажу; номер контейнера; клас небезпечних речовин", "Ідентифікаційний номер тварини**",
                "Вид тварини**", "Температурний режим***", "Одиниця виміру", "Кількість місць", "Ціна без ПДВ за одиницю, грн",
                "Загальна сума з ПДВ, грн", "Вид пакування", "Документи з вантажем", "Маса брутто, т"].map((h) => (
                <th key={h} className={`${cell} font-semibold`}>{h}</th>
              ))}
            </tr>
            <tr>{Array.from({ length: 12 }, (_, i) => <th key={i} className={`${cell} font-normal`}>{i === 0 ? "" : i}</th>)}</tr>
          </thead>
          <tbody>
            <tr>
              <td className={cell}>1</td>
              <td className={`${cell} text-left`}>{c.name}</td>
              <td className={cell}>—</td>
              <td className={cell}>—</td>
              <td className={cell}>{c.temperature || "—"}</td>
              <td className={cell}>{c.unit}</td>
              <td className={cell}>{bulk ? "—" : ""}</td>
              <td className={cell}>{money(priceNoVat)}</td>
              <td className={cell}>{money(sumWithVat)}</td>
              <td className={cell}>{c.packaging}</td>
              <td className={`${cell} text-left`}>{c.accompanying_docs || "—"}</td>
              <td className={cell}>{qty != null ? fmtNum(qty, 3) : ""}</td>
            </tr>
            <tr>
              <td className={`${cell} text-left font-semibold`} colSpan={6}>Усього:</td>
              <td className={cell}>{bulk ? "—" : ""}</td>
              <td className={cell} />
              <td className={`${cell} font-semibold`}>{money(sumWithVat)}</td>
              <td className={cell} colSpan={2} />
              <td className={`${cell} font-semibold`}>{qty != null ? fmtNum(qty, 3) : ""}</td>
            </tr>
          </tbody>
        </table>

        <div className="mt-4 grid grid-cols-2 gap-6">
          <div>
            <div className="font-semibold">Здав (відповідальна особа вантажовідправника)</div>
            <Line value={t.signed_shipper_at ? `${ttn.shipper.name} — підписано е-підписом ${fmtDateTime(t.signed_shipper_at)}` : ""} caption={CAP_PERSON} />
          </div>
          <div>
            <div className="font-semibold">Прийняв (відповідальна особа вантажоодержувача)</div>
            <Line value={t.signed_consignee_at ? `${ttn.consignee.name} — підписано е-підписом ${fmtDateTime(t.signed_consignee_at)}` : ""} caption={CAP_PERSON} />
          </div>
        </div>

        <h2 className="mt-5 text-center text-[11px] font-bold">ВАНТАЖНО-РОЗВАНТАЖУВАЛЬНІ ОПЕРАЦІЇ</h2>
        <table className="mt-1 w-full border-collapse text-center text-[9px]">
          <thead>
            <tr>
              <th className={`${cell} font-semibold`} rowSpan={2}>Операція</th>
              <th className={`${cell} font-semibold`} rowSpan={2}>Маса брутто, т</th>
              <th className={`${cell} font-semibold`} colSpan={3}>Час (год, хв)</th>
              <th className={`${cell} font-semibold`} rowSpan={2}>Підпис відповідальної особи</th>
            </tr>
            <tr>
              <th className={`${cell} font-semibold`}>прибуття</th>
              <th className={`${cell} font-semibold`}>вибуття</th>
              <th className={`${cell} font-semibold`}>простою</th>
            </tr>
            <tr>{[1, 2, 3, 4, 5, 6].map((i) => <th key={i} className={`${cell} font-normal`}>{i}</th>)}</tr>
          </thead>
          <tbody>
            <tr>
              <td className={`${cell} text-left`}>Завантаження</td>
              <td className={cell}>{t.loaded_t != null ? fmtNum(t.loaded_t, 3) : ""}{t.loading_ticket && <div className="text-[7.5px]">талон {t.loading_ticket}</div>}</td>
              <td className={cell}>{fmtDateTime(t.arrived_loading_at, true)}</td>
              <td className={cell}>{fmtDateTime(t.departed_loading_at, true)}</td>
              <td className={cell}>{stay(idle.loading.stay_min)}</td>
              <td className={cell}>{t.signed_shipper_at ? "е-підпис" : ""}</td>
            </tr>
            <tr>
              <td className={`${cell} text-left`}>Розвантаження</td>
              <td className={cell}>{t.unloaded_t != null ? fmtNum(t.unloaded_t, 3) : ""}{t.unloading_ticket && <div className="text-[7.5px]">талон {t.unloading_ticket}</div>}</td>
              <td className={cell}>{fmtDateTime(t.arrived_unloading_at, true)}</td>
              <td className={cell}>{fmtDateTime(t.delivered_at, true)}</td>
              <td className={cell}>{stay(idle.unloading.stay_min)}</td>
              <td className={cell}>{t.signed_consignee_at ? "е-підпис" : ""}</td>
            </tr>
          </tbody>
        </table>

        {/* Відмітки до ТТН після завантаження (переадресація, заміна машини чи водія) — частина документа */}
        <TtnMarks tripId={t.id} print />

        <div className="mt-4 text-[7.5px] leading-tight text-neutral-600">
          <p>** відомості заповнюються у разі перевезення туш, напівтуш, четвертин, відрубів, шматків м’яса.</p>
          <p>*** відомості заповнюються у разі перевезення харчових продуктів, які потребують дотримання температурного режиму.</p>
        </div>
      </section>
    </div>
  );
}
