import Link from "next/link";
import Logo from "@/components/Logo";
import { LEGAL_PAGES } from "./LegalPage";
import MobileMenu from "./MobileMenu";

/** Публічна частина (П-1 … П-3, П-7, П-8): спільна шапка й підвал. Без входу, без запитів до сервера. */

const NAV = [
  { href: "/carriers", label: "Для перевізників" },
  { href: "/shippers", label: "Для вантажовласників" },
  { href: "/#how", label: "Як це працює" },
  { href: "/pricing", label: "Тарифи" },
];

function PublicHeader() {
  return (
    <header className="sticky top-0 z-20 border-b border-line bg-white/95 backdrop-blur">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-5 py-3">
        <Link href="/" aria-label="Шлях — на головну" className="shrink-0">
          <Logo size={28} />
        </Link>

        {/* Широкий екран: усе в рядок */}
        <nav aria-label="Головне меню" className="hidden items-center gap-1 md:flex">
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} className="pub-nav-link">{n.label}</Link>
          ))}
          <Link href="/login" className="pub-btn-ghost ml-3">Увійти</Link>
          <Link href="/register" className="pub-btn">Зареєструвати компанію</Link>
        </nav>

        {/* Телефон: «Увійти» і меню */}
        <div className="flex items-center gap-2 md:hidden">
          <Link href="/login" className="pub-btn-ghost">Увійти</Link>
          <MobileMenu links={NAV} />
        </div>
      </div>
    </header>
  );
}

function PublicFooter() {
  return (
    <footer className="bg-plum-dark text-[14px] text-white/80">
      <div className="mx-auto grid max-w-6xl gap-8 px-5 py-10 sm:grid-cols-[1.4fr_1fr_1fr]">
        <div>
          <Logo light size={26} />
          <p className="mt-3 max-w-sm">
            Платформа прямих вантажоперевезень в Україні: замовник, перевізник, вантажовідправник і вантажоодержувач
            працюють напряму, без посередників.
          </p>
        </div>
        <div>
          <h2 className="font-semibold text-white">Учасникам</h2>
          <ul className="mt-3 flex flex-col gap-2">
            <li><Link href="/carriers" className="pub-footer-link">Для перевізників</Link></li>
            <li><Link href="/shippers" className="pub-footer-link">Для вантажовласників</Link></li>
            <li><Link href="/#how" className="pub-footer-link">Як це працює</Link></li>
            <li><Link href="/pricing" className="pub-footer-link">Тарифи</Link></li>
          </ul>
        </div>
        <div>
          <h2 className="font-semibold text-white">Кабінет</h2>
          <ul className="mt-3 flex flex-col gap-2">
            <li><Link href="/register" className="pub-footer-link">Зареєструвати компанію</Link></li>
            <li><Link href="/login" className="pub-footer-link">Увійти</Link></li>
          </ul>
        </div>
      </div>
      <div className="border-t border-white/10">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-5 gap-y-2 px-5 py-4 text-[13px] text-white/60">
          <nav aria-label="Правові документи" className="flex flex-wrap gap-x-5 gap-y-2">
            {LEGAL_PAGES.map((p) => (
              <Link key={p.href} href={p.href} className="pub-footer-link">{p.label}</Link>
            ))}
          </nav>
          <span>Тексти документів готує юрист.</span>
        </div>
      </div>
    </footer>
  );
}

export default function PublicShell({ children }: { children: React.ReactNode }) {
  return (
    <div className="pub flex min-h-screen flex-col bg-white">
      <PublicHeader />
      <main className="flex-1">{children}</main>
      <PublicFooter />
    </div>
  );
}
