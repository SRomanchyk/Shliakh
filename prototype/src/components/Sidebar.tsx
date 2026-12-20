import Link from "next/link";
import { customer } from "@/data/demo";
import ResetDemoButton from "@/components/ResetDemoButton";

type NavItem = { label: string; href: string | null; icon: React.ReactNode };

const icon = (d: string) => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);

const items: NavItem[] = [
  { label: "Мої рейси", href: "/customer", icon: icon("M3 7h11v9H3zM14 10h4l3 3v3h-7M7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM17 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4z") },
  { label: "Нова заявка", href: "/new", icon: icon("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 8v8M8 12h8") },
  { label: "Перевізники", href: "/carriers", icon: icon("M16 21v-2a4 4 0 0 0-8 0v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z") },
  { label: "Документи", href: null, icon: icon("M14 3H6v18h12V7zM14 3v4h4M9 13h6M9 17h6") },
  { label: "Електронна черга", href: null, icon: icon("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2") },
];

export default function Sidebar({ active }: { active: string }) {
  return (
    <aside className="flex w-full flex-col gap-8 bg-neutral-900 px-4 py-6 text-white md:min-h-screen md:w-64 md:shrink-0">
      <div className="flex items-center gap-3 px-2">
        <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
          <circle cx="18" cy="18" r="15" fill="none" stroke="#2dd4bf" strokeWidth="3" />
          <path d="M11 19l5 5 10-12" fill="none" stroke="#2dd4bf" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <div>
          <div className="text-xl font-extrabold tracking-tight">Шлях</div>
          <div className="text-xs text-neutral-400">гарантовані перевезення</div>
        </div>
      </div>

      <div className="rounded-xl border border-white/15 bg-white/5 px-4 py-3">
        <div className="text-xs text-neutral-400">Замовник</div>
        <div className="mt-0.5 text-sm font-semibold">{customer.name}</div>
        <div className="mt-2 flex items-center gap-1.5 text-xs text-teal-300">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
            <path d="m9 12 2 2 4-4" />
          </svg>
          {customer.accreditation}
        </div>
      </div>

      <nav aria-label="Розділи кабінету" className="flex flex-col gap-1">
        {items.map((item) =>
          item.href ? (
            <Link
              key={item.label}
              href={item.href}
              aria-current={active === item.label ? "page" : undefined}
              className={`flex min-h-11 items-center gap-3 rounded-lg px-3 text-[15px] font-semibold ${
                active === item.label ? "bg-teal-400 text-neutral-900" : "text-white hover:bg-white/10"
              }`}
            >
              {item.icon}
              {item.label}
            </Link>
          ) : (
            <span
              key={item.label}
              aria-disabled="true"
              className="flex min-h-11 cursor-not-allowed items-center gap-3 rounded-lg px-3 text-[15px] font-semibold text-neutral-400"
            >
              {item.icon}
              {item.label}
              <span className="ml-auto rounded-full bg-white/10 px-2 py-0.5 text-[11px] font-medium text-neutral-300">незабаром</span>
            </span>
          )
        )}
      </nav>

      <div className="mt-auto flex flex-col gap-1 px-2 text-xs text-neutral-400">
        <Link
          href="/driver"
          target="_blank"
          rel="noopener"
          className="mb-3 inline-flex min-h-11 items-center justify-center gap-2 rounded-lg border border-white/20 px-3 text-sm font-semibold text-white hover:bg-white/10"
        >
          Застосунок водія ↗
        </Link>
        <span>Прототип · дані демонстраційні</span>
        <ResetDemoButton />
      </div>
    </aside>
  );
}
