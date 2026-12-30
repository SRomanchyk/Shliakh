"use client";

import { useState } from "react";
import { useApi } from "@/lib/api";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { CanDo } from "@/lib/session";
import { useAction } from "@/lib/useAction";
import type {
  CarrierCriteria, CarrierCriterion, CarrierCriterionLabel, CarrierRating, CarrierRatingFull, CarrierReviews, Review,
  TripReviewState,
} from "@/lib/types";

export const fmtAvg = (v: number) => v.toLocaleString("uk-UA", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** Рейтинг перевізника коротко: «★ 4,5 · 12 відгуків» або «відгуків ще немає». */
export function RatingBadge({ rating, title = "Середня оцінка замовників після рейсів" }: { rating: CarrierRating; title?: string }) {
  if (!rating.count || rating.average == null) return <span className="text-[12px] text-quiet">відгуків ще немає</span>;
  const n = rating.count % 100;
  const word = n % 10 === 1 && n !== 11 ? "відгук" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n) ? "відгуки" : "відгуків";
  return (
    <span className="whitespace-nowrap text-[12px]" title={title}>
      <span className="text-amber-600">★</span> {fmtAvg(rating.average)} <span className="text-quiet">· {rating.count} {word}</span>
    </span>
  );
}

/** Хвиля 4: критерії відгуку замовника про перевізника (на додачу до загальної оцінки, необов'язкові). */
export const CARRIER_CRITERIA: CarrierCriterionLabel[] = [
  { key: "punctuality", label: "Вчасність" },
  { key: "cargo_condition", label: "Стан вантажу" },
  { key: "documents", label: "Документи" },
];

/** «★ 4,5 · 12 відгуків · вчасність 4,8 · стан вантажу 5,0 · документи 4,2» — профіль перевізника, пропозиції. */
export function CarrierRatingLine({ rating }: { rating: CarrierRatingFull }) {
  const criteria = rating.criteria;
  const parts = rating.count && criteria
    ? CARRIER_CRITERIA.filter((c) => criteria[c.key] != null).map((c) => `${c.label.toLowerCase()} ${fmtAvg(criteria[c.key]!)}`)
    : [];
  return (
    <span className="inline-flex flex-wrap items-baseline gap-x-2">
      <RatingBadge rating={rating} />
      {parts.length > 0 && <span className="text-[12px] text-quiet" title="Середні оцінки замовників за критеріями">{parts.join(" · ")}</span>}
    </span>
  );
}

function CriteriaLine({ criteria }: { criteria?: CarrierCriteria }) {
  if (!criteria) return null;
  const parts = CARRIER_CRITERIA.filter((c) => criteria[c.key] != null).map((c) => `${c.label}: ${criteria[c.key]} з 5`);
  return parts.length ? <div className="text-[12px]">{parts.join(" · ")}</div> : null;
}

/** Оцінка зірками 1–5; необов'язкову можна зняти повторним натисканням. */
export function ScoreInput({ label, value, onChange, optional }: {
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

export function Stars({ value }: { value: number }) {
  return (
    <span className="text-amber-600" aria-label={`${value} з 5`}>
      {"★".repeat(value)}
      <span className="text-neutral-300">{"★".repeat(5 - value)}</span>
    </span>
  );
}

/** Відповідь на відгук (перевізника — на відгук замовника, замовника — на відгук перевізника): один раз;
 *  змінити не можна, тому перед збереженням — попередження. */
export function ReplyForm({
  reviewId,
  onDone,
  url = `reviews/${reviewId}/reply`,
  placeholder = "Ваша відповідь замовникам: що сталося, що зроблено",
  audience = "Її побачать усі замовники.",
}: {
  reviewId: number;
  onDone: () => void;
  url?: string;
  placeholder?: string;
  audience?: string;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const { run, busy, error } = useAction(onDone);
  if (!open) {
    return (
      <CanDo hide>
        <button className="mt-1 text-[12px] text-teal underline" onClick={() => setOpen(true)}>Відповісти</button>
      </CanDo>
    );
  }
  return (
    <form
      className="mt-1 flex flex-col gap-2 border-l-2 border-teal pl-3"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await run(url, { text })) setOpen(false);
      }}
    >
      <textarea
        className="field h-auto py-1"
        rows={3}
        maxLength={1000}
        required
        placeholder={placeholder}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <p className="text-[12px] text-quiet">Відповісти можна лише один раз; змінити відповідь потім не вийде. {audience}</p>
      {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
      <div className="flex gap-2">
        <button className="btn" disabled={busy || !text.trim()}>Опублікувати відповідь</button>
        <button type="button" className="btn-secondary" onClick={() => setOpen(false)}>Скасувати</button>
      </div>
    </form>
  );
}

function ReviewItem({ r, canReply = false, onReplied }: { r: Review; canReply?: boolean; onReplied?: () => void }) {
  return (
    <li className="py-2 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-2">
        <Stars value={r.rating} />
        {r.customer && <span className="text-[12px]">{r.customer}</span>}
        <span className="ml-auto text-[12px] text-quiet">{fmtDate(r.created_at)}</span>
      </div>
      <CriteriaLine criteria={r.criteria} />
      {r.comment && <div className="whitespace-pre-line">{r.comment}</div>}
      <div className="text-[12px] text-quiet">{r.cargo_name}{r.ttn_number && ` · ТТН ${r.ttn_number}`}</div>
      {r.reply && (
        <div className="mt-1 border-l-2 border-teal pl-3">
          <div className="text-[12px] text-quiet">Відповідь перевізника · {fmtDate(r.reply.created_at)}</div>
          <div className="whitespace-pre-line">{r.reply.text}</div>
        </div>
      )}
      {!r.reply && canReply && onReplied && <ReplyForm reviewId={r.id} onDone={onReplied} />}
    </li>
  );
}

/** Відгуки про перевізника: бачать сам перевізник і акредитовані замовники платформи
 *  (неакредитованому сервер повертає пояснення — показуємо його замість списку).
 *  Перевізник на своїй сторінці може один раз відповісти на кожен відгук. */
export function CarrierReviewsList({ carrierId, limit }: { carrierId: number; limit?: number }) {
  const { data, error, reload } = useApi<CarrierReviews>(`companies/${carrierId}/reviews`);
  if (error) return <p className="text-[12px] text-quiet">{error.message}</p>;
  if (!data) return <p className="text-[12px] text-quiet">Завантаження…</p>;
  const items = limit ? data.reviews.slice(0, limit) : data.reviews;
  return (
    <div>
      <div className="mb-2"><CarrierRatingLine rating={data.rating} /></div>
      {items.length ? (
        <ul className="flex flex-col divide-y divide-line">{items.map((r) => <ReviewItem key={r.id} r={r} canReply={data.can_reply} onReplied={reload} />)}</ul>
      ) : (
        <p className="text-quiet">Відгуків ще немає. Замовники залишають їх після доставки рейсу.</p>
      )}
    </div>
  );
}

const NO_SCORES: Record<CarrierCriterion, number> = { punctuality: 0, cargo_condition: 0, documents: 0 };

/** Відгук замовника про перевізника за рейсом: оцінка 1–5, за бажанням — критерії (вчасність, стан вантажу,
 *  документи) і коментар; змінити — протягом 7 днів. */
export function TripReview({ tripId, carrierTitle }: { tripId: number; carrierTitle: string }) {
  const { data, reload } = useApi<TripReviewState>(`trips/${tripId}/review`);
  const { run, busy, error } = useAction(reload);
  const [editing, setEditing] = useState(false);
  const [rating, setRating] = useState(0);
  const [criteria, setCriteria] = useState<Record<CarrierCriterion, number>>(NO_SCORES);
  const [comment, setComment] = useState("");
  if (!data) return null;
  const { review } = data;
  if (!review && !data.can_write) return null; // відгук ще не можна залишити (рейс не доставлено)

  const startEdit = () => {
    setRating(review?.rating ?? 0);
    setCriteria({
      punctuality: review?.criteria?.punctuality ?? 0, cargo_condition: review?.criteria?.cargo_condition ?? 0,
      documents: review?.criteria?.documents ?? 0,
    });
    setComment(review?.comment ?? "");
    setEditing(true);
  };

  return (
    <section className="sheet">
      <h2 className="mb-2 text-[13px] font-semibold text-plum">Відгук про перевізника</h2>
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
            Рейс доставлено. Оцініть перевізника {carrierTitle}: оцінку побачать інші замовники, коли обиратимуть перевізника.
          </p>
          <button className="btn" onClick={startEdit}>Залишити відгук</button>
        </>
      )}
      {editing && (
        <form
          className="flex flex-col gap-2"
          onSubmit={async (e) => {
            e.preventDefault();
            const scores = Object.fromEntries(Object.entries(criteria).map(([k, v]) => [k, v || null]));
            if (await run(`trips/${tripId}/review`, { rating, criteria: scores, comment })) setEditing(false);
          }}
        >
          <ScoreInput label="Загальна оцінка" value={rating} onChange={setRating} />
          {(data.criteria?.length ? data.criteria : CARRIER_CRITERIA).map((c) => (
            <ScoreInput key={c.key} label={c.label} value={criteria[c.key]} optional
              onChange={(v) => setCriteria((x) => ({ ...x, [c.key]: v }))} />
          ))}
          <textarea
            className="field h-auto py-1"
            rows={3}
            maxLength={500}
            placeholder="Коротко: що було добре, що варто покращити, зв’язок з водієм"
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
