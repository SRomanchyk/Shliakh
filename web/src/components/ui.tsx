import Link from "next/link";

/** Кольори статусів замовлень, рейсів і договорів. */
const TONE: Record<string, string> = {
  // замовлення
  draft: "bg-neutral-200 text-neutral-700",
  published: "bg-sky-100 text-sky-900",
  contracting: "bg-amber-100 text-amber-900",
  in_progress: "bg-teal-light text-teal-dark",
  completed: "bg-emerald-100 text-emerald-900",
  cancelled: "bg-neutral-200 text-neutral-500 line-through",
  // рейси
  planned: "bg-neutral-200 text-neutral-700",
  loading: "bg-amber-100 text-amber-900",
  in_transit: "bg-teal text-white",
  unloading: "bg-violet-100 text-violet-900",
  delivered: "bg-emerald-100 text-emerald-900",
  dispute: "bg-red-100 text-red-800",
  // пропозиції й договори
  pending: "bg-sky-100 text-sky-900",
  accepted: "bg-emerald-100 text-emerald-900",
  rejected: "bg-neutral-200 text-neutral-500",
  withdrawn: "bg-neutral-200 text-neutral-500",
  signed_customer: "bg-amber-100 text-amber-900",
  signed: "bg-emerald-100 text-emerald-900",
  // оплата рейсу
  awaiting: "bg-amber-100 text-amber-900",
  reserved: "bg-sky-100 text-sky-900",
  paid: "bg-emerald-100 text-emerald-900",
  refund: "bg-neutral-200 text-neutral-700",
  // спори (rejected — як у пропозицій)
  open: "bg-red-100 text-red-800",
  escalated: "bg-red-100 text-red-800",
  review: "bg-amber-100 text-amber-900",
  decided: "bg-amber-100 text-amber-900",
  settled: "bg-emerald-100 text-emerald-900",
  resolved: "bg-emerald-100 text-emerald-900",
  objected: "bg-neutral-200 text-neutral-700",
  // фінансові документи: акт чекає підпису (акти платформи, рахунки й акти на фрахт)
  issued: "bg-amber-100 text-amber-900",
  // документи компанії
  approved: "bg-emerald-100 text-emerald-900",
  expired: "bg-red-100 text-red-800",
};

export function Badge({ code, children }: { code: string; children: React.ReactNode }) {
  return <span className={`badge ${TONE[code] ?? "bg-neutral-200 text-neutral-700"}`}>{children}</span>;
}

export function ProgressBar({ percent }: { percent: number }) {
  const p = Math.max(0, Math.min(100, percent));
  return (
    <div className="h-1.5 w-full min-w-24 overflow-hidden rounded-full bg-neutral-200" role="progressbar" aria-valuenow={p} aria-valuemin={0} aria-valuemax={100}>
      <div className="h-full rounded-full bg-teal" style={{ width: `${p}%` }} />
    </div>
  );
}

/** Рядок над вмістом: «хлібні крихти», заголовок і кнопки праворуч. */
export function ControlPanel({
  crumbs = [],
  title,
  children,
}: {
  crumbs?: { label: string; href: string }[];
  title: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div className="control-panel">
      <h1 className="flex min-w-0 flex-wrap items-center gap-1.5 text-[15px]">
        {crumbs.map((c) => (
          <span key={c.href} className="flex items-center gap-1.5">
            <Link href={c.href}>{c.label}</Link>
            <span className="text-quiet">/</span>
          </span>
        ))}
        <span className="font-semibold">{title}</span>
      </h1>
      {children && <div className="flex w-full flex-wrap items-center gap-2 sm:ml-auto sm:w-auto">{children}</div>}
    </div>
  );
}

/** Стан завантаження й помилки для будь-якого екрана. */
export function Loading({ error, loading }: { error?: { message: string } | null; loading?: boolean }) {
  if (error) return <p role="alert" className="p-4 text-red-700">{error.message}</p>;
  if (loading) return <p className="p-4 text-quiet">Завантаження…</p>;
  return null;
}

/** Підпис і значення у формі-картці (як група полів в Odoo). */
export function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[112px_minmax(0,1fr)] gap-2 py-0.5 sm:grid-cols-[160px_minmax(0,1fr)] sm:gap-3">
      <dt className="label pt-px">{label}</dt>
      <dd className="break-words">{children === "" || children == null ? <span className="text-quiet">—</span> : children}</dd>
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="px-3 py-6 text-center text-quiet">{children}</p>;
}

/** Низ довгого списку: «Показано 50 з 3000» і кнопка «Показати ще» (наступні рядки — із сервера). */
export function LoadMore({
  shown,
  total,
  hasMore,
  loading,
  onMore,
}: {
  shown: number;
  total: number;
  hasMore: boolean;
  loading: boolean;
  onMore: () => void;
}) {
  if (!total) return null;
  return (
    <div className="flex flex-wrap items-center justify-center gap-3 px-3 py-3 text-[12px] text-quiet">
      <span aria-live="polite">Показано {shown} з {total}</span>
      {hasMore && (
        <button className="btn-secondary pointer-coarse:h-10 pointer-coarse:px-4" disabled={loading} onClick={onMore}>
          Показати ще
        </button>
      )}
      {loading && shown > 0 && <span>Завантаження…</span>}
    </div>
  );
}

/** Поля «з … по …» для фільтра за датою (порожньо — без обмеження). */
export function DateRange({
  from,
  to,
  onChange,
  label = "Дата",
}: {
  from: string;
  to: string;
  onChange: (from: string, to: string) => void;
  label?: string;
}) {
  return (
    <span className="flex items-center gap-1" role="group" aria-label={label}>
      <span className="text-[12px] text-quiet">{label} з</span>
      <input type="date" className="field w-[8.5rem]" aria-label={`${label} з`} value={from} onChange={(e) => onChange(e.target.value, to)} />
      <span className="text-[12px] text-quiet">по</span>
      <input type="date" className="field w-[8.5rem]" aria-label={`${label} по`} value={to} onChange={(e) => onChange(from, e.target.value)} />
    </span>
  );
}
