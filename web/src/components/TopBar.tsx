"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import Logo from "./Logo";
import NotificationBell from "./NotificationBell";
import { useAccess, useSession } from "@/lib/session";
import type { Company, Permission } from "@/lib/types";

/** perm — розділ лише для посад із цим правом (напр. «Фінанси» — хто бачить суми, docs/roles-draft.md). */
type Item = { label: string; href: string; ready: boolean; show: (c: Company) => boolean; perm?: Permission };

const any = () => true;
const customer = (c: Company) => c.is_customer;
const carrier = (c: Company) => c.is_carrier;
const site = (c: Company) => c.is_shipper || c.is_consignee;

/** Розділи кабінету залежать від ролей компанії (розділ 4 структури). */
export const NAV: Item[] = [
  { label: "Огляд", href: "/cabinet", ready: true, show: any },
  { label: "Доступні замовлення", href: "/cabinet/market", ready: true, show: carrier },
  { label: "Замовлення", href: "/cabinet/orders", ready: true, show: (c) => customer(c) || carrier(c) || site(c) },
  { label: "Рейси", href: "/cabinet/trips", ready: true, show: any },
  { label: "Реєстр ТТН", href: "/cabinet/ttn", ready: true, show: any }, // реєстр ТТН: усі мої ТТН у будь-якій ролі (хвиля 5)
  { label: "Карта", href: "/cabinet/map", ready: true, show: any },
  { label: "Фінанси", href: "/cabinet/finance", ready: true, show: (c) => customer(c) || carrier(c), perm: "money" },
  // дашборди за період (хвиля 5): розділ для кожної ролі компанії, суми — лише посадам із правом «суми»
  { label: "Аналітика", href: "/cabinet/analytics", ready: true, show: any },
  { label: "Автопарк", href: "/cabinet/fleet", ready: true, show: carrier },
  { label: "Точки", href: "/cabinet/points", ready: true, show: site },
  { label: "Черга", href: "/cabinet/queue", ready: true, show: site }, // черга (хвиля 2)
  { label: "Контрагенти", href: "/cabinet/counterparties", ready: true, show: any },
  { label: "Компанія", href: "/cabinet/company", ready: true, show: any },
  { label: "Колеги", href: "/cabinet/team", ready: true, show: any },
];

export default function TopBar() {
  const { me, company, membership, logout } = useSession();
  const { can } = useAccess();
  const path = usePathname();
  const items = NAV.filter((i) => i.show(company) && (!i.perm || can(i.perm)));
  const [menu, setMenu] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const isActive = (href: string) => (href === "/cabinet" ? path === "/cabinet" : path.startsWith(href));

  // Меню на телефоні: закрити кліком поза ним або клавішею Esc
  useEffect(() => {
    if (!menu) return;
    const onClick = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setMenu(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMenu(false);
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [menu]);

  return (
    <header className="sticky top-0 z-[1500] bg-plum text-white print:hidden lg:static">
      <div ref={box} className="relative flex h-11 items-center gap-1 px-2 sm:px-3 lg:h-10">
        {/* Телефон і планшет: розділи — у випадному меню «☰» */}
        <button
          type="button"
          onClick={() => setMenu(!menu)}
          aria-expanded={menu}
          aria-controls="cabinet-menu"
          aria-label={menu ? "Закрити меню" : "Відкрити меню розділів"}
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded text-white hover:bg-plum-dark lg:hidden"
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
            {menu ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
          </svg>
        </button>
        <Link href="/cabinet" className="mr-1 shrink-0 lg:mr-3" aria-label="Шлях — огляд" onClick={() => setMenu(false)}>
          <Logo light size={20} />
        </Link>
        <nav aria-label="Розділи кабінету" className="hidden items-center overflow-x-auto lg:flex">
          {items.map((i) => {
            const active = isActive(i.href);
            return i.ready ? (
              <Link
                key={i.href}
                href={i.href}
                aria-current={active ? "page" : undefined}
                className={`flex h-10 items-center px-3 text-[13px] whitespace-nowrap text-white hover:bg-plum-dark hover:text-white ${active ? "bg-plum-dark font-semibold" : ""}`}
              >
                {i.label}
              </Link>
            ) : (
              <span key={i.href} title="Незабаром" className="flex h-10 cursor-not-allowed items-center px-3 text-[13px] whitespace-nowrap text-white/45">
                {i.label}
              </span>
            );
          })}
        </nav>

        <div className="ml-auto flex min-w-0 items-center gap-1 text-[12px] sm:gap-3">
          <NotificationBell />
          <span className="truncate font-semibold" title={company.title}>{company.title}</span>
          <span className="hidden whitespace-nowrap text-white/80 xl:inline">
            {me.first_name} {me.last_name} · {membership.position_display.toLowerCase()}
          </span>
          <button onClick={logout} className="hidden h-7 shrink-0 rounded px-2 text-white hover:bg-plum-dark sm:block">Вийти</button>
        </div>

        {menu && (
          <nav
            id="cabinet-menu"
            aria-label="Розділи кабінету"
            className="absolute inset-x-0 top-full max-h-[calc(100dvh-2.75rem)] overflow-y-auto border-t border-plum-dark bg-plum pb-2 shadow-lg lg:hidden"
          >
            <ul className="sm:grid sm:grid-cols-2">
              {items.map((i) => {
                const active = isActive(i.href);
                return (
                  <li key={i.href}>
                    {i.ready ? (
                      <Link
                        href={i.href}
                        aria-current={active ? "page" : undefined}
                        onClick={() => setMenu(false)}
                        className={`flex h-11 items-center px-4 text-[14px] text-white hover:bg-plum-dark hover:text-white ${active ? "bg-plum-dark font-semibold" : ""}`}
                      >
                        {i.label}
                      </Link>
                    ) : (
                      <span className="flex h-11 items-center px-4 text-[14px] text-white/45">{i.label} · незабаром</span>
                    )}
                  </li>
                );
              })}
            </ul>
            <div className="mt-1 flex items-center gap-3 border-t border-white/20 px-4 pt-2 text-[12px]">
              <span className="min-w-0 flex-1 text-white/80">
                {me.first_name} {me.last_name} · {membership.position_display.toLowerCase()}
              </span>
              <button onClick={logout} className="h-10 shrink-0 rounded border border-white/40 px-4 text-[13px] text-white hover:bg-plum-dark">Вийти</button>
            </div>
          </nav>
        )}
      </div>
    </header>
  );
}
