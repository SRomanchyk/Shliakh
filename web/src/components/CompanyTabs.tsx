"use client";

import Link from "next/link";
import { useAccess } from "@/lib/session";

/** Вкладки розділу «Компанія»: профіль і «Інтеграції» (лише адміністратор компанії). Звичайному
 * працівнику вкладка одна — рядок не показуємо. */
export default function CompanyTabs({ active }: { active: "profile" | "integrations" }) {
  const { can } = useAccess();
  if (!can("team")) return null;
  const tabs = [
    { key: "profile", label: "Профіль і документи", href: "/cabinet/company" },
    { key: "integrations", label: "Інтеграції", href: "/cabinet/company/integrations" },
  ] as const;
  return (
    <div className="flex gap-1 overflow-x-auto border-b border-line bg-white px-2 sm:px-4" role="tablist">
      {tabs.map((t) => (
        <Link
          key={t.key}
          href={t.href}
          role="tab"
          aria-selected={active === t.key}
          className={`-mb-px shrink-0 border-b-2 px-3 whitespace-nowrap py-1.5 text-[13px] no-underline pointer-coarse:py-2.5 ${active === t.key ? "border-teal font-semibold text-teal" : "border-transparent text-neutral-600 hover:text-neutral-900"}`}
        >
          {t.label}
        </Link>
      ))}
    </div>
  );
}
