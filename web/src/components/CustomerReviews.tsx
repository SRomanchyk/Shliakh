"use client";

/* Відгуки перевізників про замовників (рішення 29.12.2026, хвиля 2) — дзеркало Reviews.tsx.
 * Перевізник після доставки ставить замовнику оцінку 1–5, оцінки за критеріями (оплата, простої, вага)
 * і коментар; замовник може один раз відповісти. Список бачать сам замовник і акредитовані перевізники. */

import { useState } from "react";
import { fmtAvg, RatingBadge, ReplyForm, Stars } from "@/components/Reviews";
import { useApi } from "@/lib/api";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { useAction } from "@/lib/useAction";
import type {
  CriterionLabel, CustomerCriterion, CustomerRating, CustomerReview, CustomerReviews, TripCustomerReviewState,
} from "@/lib/types";

const CRITERIA: CriterionLabel[] = [
  { key: "payment", label: "Своєчасність оплати" },
  { key: "idle", label: "Простої на точках" },
  { key: "weight", label: "Чесність ваги" },
];

/** «★ 4,5 · 12 відгуків · оплата 4,8 · простої 3,9 · вага 5,0» — для панелі угоди й картки контрагента. */
export function CustomerRatingLine({ rating }: { rating: CustomerRating }) {
  if (!rating.count) return <span className="text-[12px] text-quiet">відгуків перевізників ще немає</span>;
  const parts = CRITERIA.filter((c) => rating.criteria[c.key] != null)
    .map((c) => `${c.label.toLowerCase()} ${fmtAvg(rating.criteria[c.key]!)}`);
  return (
    <span className="flex flex-wrap items-baseline gap-x-2" title="Середні оцінки перевізників після рейсів">
      <RatingBadge rating={rating} title="Середня оцінка перевізників після рейсів" />
      {parts.length > 0 && <span className="text-[12px] text-quiet">{parts.join(" · ")}</span>}
    </span>
  );
}

function CriteriaLine({ r }: { r: CustomerReview }) {
  const parts = CRITERIA.filter((c) => r.criteria[c.key] != null).map((c) => `${c.label}: ${r.criteria[c.key]} з 5`);
  return parts.length ? <div className="text-[12px]">{parts.join(" · ")}</div> : null;
}

function ReviewItem({ r, canReply = false, onReplied }: { r: CustomerReview; canReply?: boolean; onReplied?: () => void }) {
  return (
    <li className="py-2 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-2">
        <Stars value={r.rating} />
        {r.carrier && <span className="text-[12px]">{r.carrier}</span>}
        <span className="ml-auto text-[12px] text-quiet">{fmtDate(r.created_at)}</span>
      </div>
      <CriteriaLine r={r} />
      {r.comment && <div className="whitespace-pre-line">{r.comment}</div>}
      <div className="text-[12px] text-quiet">{r.cargo_name}{r.ttn_number && ` · ТТН ${r.ttn_number}`}</div>
      {r.reply && (
        <div className="mt-1 border-l-2 border-teal pl-3">
          <div className="text-[12px] text-quiet">Відповідь замовника · {fmtDate(r.reply.created_at)}</div>
          <div className="whitespace-pre-line">{r.reply.text}</div>
        </div>
      )}
      {!r.reply && canReply && onReplied && (
        <ReplyForm reviewId={r.id} onDone={onReplied} url={`customer-reviews/${r.id}/reply`}
          placeholder="Ваша відповідь перевізникам: що сталося, що зроблено" audience="Її побачать усі перевізники." />
      )}
    </li>
  );
}

/** Відгуки про замовника: бачать сам замовник (може відповісти) і акредитовані перевізники. */
export function CustomerReviewsList({ customerId, limit }: { customerId: number; limit?: number }) {
  const { data, error, reload } = useApi<CustomerReviews>(`companies/${customerId}/customer-reviews`);
  if (error) return <p className="text-[12px] text-quiet">{error.message}</p>;
  if (!data) return <p className="text-[12px] text-quiet">Завантаження…</p>;
  const items = limit ? data.reviews.slice(0, limit) : data.reviews;
  return (
    <div>
      <div className="mb-2"><CustomerRatingLine rating={data.rating} /></div>
      {items.length ? (
        <ul className="flex flex-col divide-y divide-line">
          {items.map((r) => <ReviewItem key={r.id} r={r} canReply={data.can_reply} onReplied={reload} />)}
        </ul>
      ) : (
        <p className="text-quiet">Відгуків ще немає. Перевізники залишають їх після доставки рейсу.</p>
      )}
    </div>
  );
}

function ScoreInput({ label, value, onChange, optional }: {
  label: string; value: number; onChange: (v: number) => void; optional?: boolean;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="w-44 text-[12px]">{label}{optional && <span className="text-quiet"> (необов’язково)</span>}</span>
      <span className="flex gap-1" role="radiogroup" aria-label={`${label}: від 1 до 5`}>
        {[1, 2, 3, 4, 5].map((v) => (
          <button key={v} type="button" role="radio" aria-checked={value === v} aria-label={`${v} з 5`}
            className={`text-[20px] leading-none ${v <= value ? "text-amber-600" : "text-neutral-300"}`}
            onClick={() => onChange(optional && value === v ? 0 : v)}>
            ★
          </button>
        ))}
      </span>
    </div>
  );
}

/** Відгук перевізника про замовника за рейсом (картка рейсу): оцінка, критерії, коментар; змінити — 7 днів. */
export function TripCustomerReview({ tripId }: { tripId: number }) {
  const { data, reload } = useApi<TripCustomerReviewState>(`trips/${tripId}/customer-review`);
  const { run, busy, error } = useAction(reload);
  const [editing, setEditing] = useState(false);
  const [rating, setRating] = useState(0);
  const [criteria, setCriteria] = useState<Record<CustomerCriterion, number>>({ payment: 0, idle: 0, weight: 0 });
  const [comment, setComment] = useState("");
  if (!data) return null;
  const { review } = data;
  if (!review && !data.can_write) return null; // рейс ще не доставлено або це не перевізник

  const startEdit = () => {
    setRating(review?.rating ?? 0);
    setCriteria({
      payment: review?.criteria.payment ?? 0, idle: review?.criteria.idle ?? 0, weight: review?.criteria.weight ?? 0,
    });
    setComment(review?.comment ?? "");
    setEditing(true);
  };
  const labels = data.criteria.length ? data.criteria : CRITERIA;

  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Відгук про замовника</h2>
      {review && !editing && (
        <>
          <ul><ReviewItem r={review} canReply={data.can_reply} onReplied={reload} /></ul>
          {data.can_edit && (
            <div className="mt-2 flex items-center gap-2">
              <button className="btn-secondary" onClick={startEdit}>Змінити</button>
              <span className="text-[12px] text-quiet">можна до {fmtDateTime(review.editable_until)}</span>
            </div>
          )}
        </>
      )}
      {!review && !editing && (
        <>
          <p className="mb-2 text-[12px] text-quiet">
            Рейс доставлено. Оцініть замовника {data.customer.title}: оплату, простої на точках і чесність ваги.
            Оцінку побачать інші перевізники, коли обиратимуть замовлення.
          </p>
          <button className="btn" onClick={startEdit}>Залишити відгук</button>
        </>
      )}
      {editing && (
        <form
          className="flex flex-col gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            const body = {
              rating, comment,
              criteria: Object.fromEntries(Object.entries(criteria).map(([k, v]) => [k, v || null])),
            };
            if (await run(`trips/${tripId}/customer-review`, body)) setEditing(false);
          }}
        >
          <ScoreInput label="Загальна оцінка" value={rating} onChange={setRating} />
          {labels.map((c) => (
            <ScoreInput key={c.key} label={c.label} value={criteria[c.key]} optional
              onChange={(v) => setCriteria((x) => ({ ...x, [c.key]: v }))} />
          ))}
          <p className="text-[12px] text-quiet">Простої: 5 — без простоїв, 1 — довгі простої. Повторний натиск на зірку критерію знімає оцінку.</p>
          <textarea
            className="field h-auto py-1"
            rows={3}
            maxLength={500}
            placeholder="Коротко: як швидко резервували оплату, скільки стояли на точках, чи збіглася вага"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />
          {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
          <div className="flex gap-2">
            <button className="btn" disabled={busy || rating < 1}>Зберегти</button>
            <button type="button" className="btn-secondary" onClick={() => setEditing(false)}>Скасувати</button>
          </div>
        </form>
      )}
    </section>
  );
}
