"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import Logo from "./Logo";
import { useSession } from "@/lib/session";
import type { Company } from "@/lib/types";

type Item = { label: string; href: string; ready: boolean; show: (c: Company) => boolean };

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
  { label: "Карта", href: "/cabinet/map", ready: true, show: any },
  { label: "Фінанси", href: "/cabinet/finance", ready: true, show: (c) => customer(c) || carrier(c) },
  { label: "Автопарк", href: "/cabinet/fleet", ready: true, show: carrier },
  { label: "Точки", href: "/cabinet/points", ready: true, show: site },
  { label: "Компанія", href: "/cabinet/company", ready: true, show: any },
];

export default function TopBar() {
  const { me, company, membership, switchCompany, logout } = useSession();
  const path = usePathname();
  const items = NAV.filter((i) => i.show(company));

  return (
    <header className="bg-plum text-white print:hidden">
      <div className="flex h-10 items-center gap-1 px-3">
        <Link href="/cabinet" className="mr-3" aria-label="Шлях — огляд">
          <Logo light size={20} />
        </Link>
        <nav aria-label="Розділи кабінету" className="flex items-center overflow-x-auto">
          {items.map((i) => {
            const active = i.href === "/cabinet" ? path === "/cabinet" : path.startsWith(i.href);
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

        <div className="ml-auto flex items-center gap-3 text-[12px]">
          {me.memberships.length > 1 ? (
            <select
              aria-label="Компанія"
              value={company.id}
              onChange={(e) => switchCompany(Number(e.target.value))}
              className="h-7 rounded border border-white/30 bg-plum-dark px-2 text-white"
            >
              {me.memberships.map((m) => (
                <option key={m.company.id} value={m.company.id}>{m.company.title}</option>
              ))}
            </select>
          ) : (
            <span className="font-semibold">{company.title}</span>
          )}
          <span className="hidden text-white/80 sm:inline">
            {me.first_name} {me.last_name} · {membership.position_display.toLowerCase()}
          </span>
          <button onClick={logout} className="h-7 rounded px-2 text-white hover:bg-plum-dark">Вийти</button>
        </div>
      </div>
    </header>
  );
}
