"use client";

import Link from "next/link";
import { useAccess, useSession } from "@/lib/session";

/** Вкладки розділу «Компанія»: профіль, «Серія ТТН» (вантажовідправнику, хвиля 5) і «Інтеграції» (лише
 * адміністратор компанії). Якщо вкладка одна — рядок не показуємо. */
export default function CompanyTabs({ active }: { active: "profile" | "ttn" | "integrations" }) {
  const { can } = useAccess();
  const { company } = useSession();
  const tabs = [
    { key: "profile", label: "Профіль і документи", href: "/cabinet/company", show: true },
    { key: "ttn", label: "Серія ТТН", href: "/cabinet/company/ttn", show: company.is_shipper },
    { key: "integrations", label: "Інтеграції", href: "/cabinet/company/integrations", show: can("team") },
  ].filter((t) => t.show);
  if (tabs.length < 2) return null;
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
