"use client";

import Link from "next/link";
import { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { MarketDetailPanel } from "@/components/MarketDetailPanel";
import SharedOrderCard from "@/components/SharedOrderCard";
import { ControlPanel, Loading } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtNum } from "@/lib/format";
import type { MarketDetail, SharedOrder } from "@/lib/types";

type Accepted = { ok: true; allocation: number; order: number; contract_path: string };

/** «Погоджуюсь» за особистим посиланням: підтвердження умов → прийнята пропозиція й договір-заявка. */
function AcceptBox({ token, d, onDone }: { token: string; d: SharedOrder; onDone: (path: string) => void }) {
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const v = d.viewer!;
  const offer = d.offer!;
  const unit = d.order.rate_unit === "per_t" ? "грн/т" : "грн/рейс";

  if (v.accepted_by_me && v.order_id && v.allocation_id) {
    return (
      <section className="sheet text-[13px]">
        <p className="font-semibold text-teal-dark">Ви погодилися на ці умови.</p>
        <Link href={`/cabinet/orders/${v.order_id}/contract/${v.allocation_id}`} className="btn mt-2 h-9 px-4">
          Відкрити договір-заявку
        </Link>
      </section>
    );
  }
  if (!v.can_accept) {
    return (
      <section className="sheet text-[13px]">
        <p role="status">{v.reason}</p>
        {v.allocation_id && v.order_id && (
          <Link href={`/cabinet/orders/${v.order_id}`} className="mt-2 inline-block">Ваш розподіл у цьому замовленні →</Link>
        )}
        {v.is_carrier && v.reason?.includes("акредитації") && (
          <Link href="/cabinet/company" className="btn-secondary mt-2 h-9 px-4">Перейти до сторінки «Компанія»</Link>
        )}
      </section>
    );
  }

  async function accept() {
    setBusy(true);
    setError(null);
    try {
      const r = await api<Accepted>(`share/${encodeURIComponent(token)}/accept`, { method: "POST", body: {} });
      onDone(r.contract_path);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
      setBusy(false);
    }
  }

  return (
    <section className="sheet flex flex-col gap-2 text-[13px]">
      {!confirm ? (
        <button type="button" className="btn h-9 self-start px-5" onClick={() => setConfirm(true)}>Погоджуюсь</button>
      ) : (
        <div role="alertdialog" className="rounded border border-amber-200 bg-amber-50 p-3">
          <p>
            Ваша компанія везе <b>{offer.trips} рейс(ів)</b> ({fmtNum(offer.volume_t)} т) за ставкою{" "}
            <b>{fmtNum(offer.rate)} {unit}</b> з ПДВ на умовах замовлення (простій, скасування). Одразу з’явиться
            договір-заявка: спершу її підписує замовник, потім ви.
          </p>
          <div className="mt-2 flex gap-2">
            <button type="button" className="btn" disabled={busy} onClick={accept}>
              {busy ? "Погоджуємо…" : "Так, погоджуюсь"}
            </button>
            <button type="button" className="btn-secondary" disabled={busy} onClick={() => setConfirm(false)}>Скасувати</button>
          </div>
        </div>
      )}
      {error && <p role="alert" className="text-red-700">{error}</p>}
    </section>
  );
}

/** Звичайне посилання: замовлення є в «Доступних замовленнях» перевізника — та сама панель, що й на карті. */
function MarketCard({ orderId, onChanged }: { orderId: number; onChanged: () => void }) {
  const router = useRouter();
  const detail = useApi<MarketDetail>(`market/${orderId}`);
  return (
    <section className="sheet p-0">
      <MarketDetailPanel detail={detail.data} error={detail.error} loading={detail.loading}
        onClose={() => router.push("/cabinet/market")}
        onChanged={() => { detail.reload(); onChanged(); }} />
    </section>
  );
}

/** Замовлення за посиланням у кабінеті (рішення 30.12.2026): звичайне — картка з «Запропонувати», особисте —
 *  умови замовника й «Погоджуюсь». Якщо не можна — пояснення, чому і що робити. */
export default function SharedOrderView() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const { data: d, error, loading, reload } = useApi<SharedOrder>(`share/${encodeURIComponent(token)}`);
  const title = d ? `№${d.order.number}` : "…";
  const v = d?.viewer;

  return (
    <>
      <ControlPanel crumbs={[{ label: "Доступні замовлення", href: "/cabinet/market" }]} title={`Замовлення за посиланням ${title}`} />
      <div className="mx-auto flex max-w-3xl flex-col gap-3 p-3 sm:p-4">
        {!d && <Loading error={error} loading={loading} />}
        {d && v?.own_order && (
          <section className="sheet text-[13px]">
            <p>Це замовлення вашої компанії — так його побачать перевізники за посиланням.</p>
            <Link href={`/cabinet/orders/${v.order_id}`} className="btn mt-2 h-9 px-4">До картки замовлення</Link>
          </section>
        )}
        {d && v && !v.own_order && d.kind === "open" && v.in_market && v.order_id ? (
          <MarketCard orderId={v.order_id} onChanged={reload} />
        ) : (
          d && <SharedOrderCard d={d} />
        )}
        {d && v && !v.own_order && d.kind === "personal" && (
          <AcceptBox token={token} d={d} onDone={(path) => router.push(path)} />
        )}
        {d && v && !v.own_order && d.kind === "open" && !(v.in_market && v.order_id) && (
          <section className="sheet text-[13px]">
            <p role="status">{v.reason ?? "Подати пропозицію зараз не можна."}</p>
            {v.allocation_id && v.order_id && (
              <Link href={`/cabinet/orders/${v.order_id}`} className="mt-2 inline-block">Ваш розподіл у цьому замовленні →</Link>
            )}
          </section>
        )}
      </div>
    </>
  );
}
