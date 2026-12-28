"use client";

import { useState } from "react";
import Link from "next/link";

/** Меню публічних сторінок на телефоні: розгортається кнопкою, закривається після вибору. */
export default function MobileMenu({ links }: { links: { href: string; label: string }[] }) {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  return (
    <div className="relative">
      <button type="button" className="pub-btn-ghost" aria-expanded={open} aria-controls="pub-mobile-menu"
        aria-label={open ? "Закрити меню" : "Відкрити меню"} onClick={() => setOpen((v) => !v)}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
          strokeLinecap="round" aria-hidden="true">
          {open ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
        </svg>
      </button>
      {open && (
        <nav id="pub-mobile-menu" aria-label="Головне меню"
          className="absolute right-0 mt-2 flex w-64 flex-col gap-1 rounded-lg border border-line bg-white p-2 shadow-lg">
          {links.map((n) => (
            <Link key={n.href} href={n.href} className="pub-nav-link" onClick={close}>{n.label}</Link>
          ))}
          <Link href="/register" className="pub-btn mt-1" onClick={close}>Зареєструвати компанію</Link>
        </nav>
      )}
    </div>
  );
}
