import type { Metadata } from "next";
import Link from "next/link";
import Sidebar from "@/components/Sidebar";
import TripsOverview from "@/components/TripsOverview";

export const metadata: Metadata = { title: "Кабінет замовника — Шлях" };

export default function MyTripsPage() {
  return (
    <div className="flex min-h-screen flex-col bg-neutral-50 text-neutral-900 md:flex-row">
      <Sidebar active="Мої рейси" />
      <main className="min-w-0 flex-1 px-5 py-8 md:px-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-700">Кабінет замовника</p>
            <h1 className="mt-1 text-3xl font-extrabold tracking-tight md:text-4xl">Мої рейси</h1>
          </div>
          <Link
            href="/new"
            className="inline-flex min-h-11 items-center gap-2 rounded-full bg-teal-400 px-5 font-semibold text-neutral-900 hover:bg-teal-300"
          >
            + Нова заявка
          </Link>
        </div>

        <TripsOverview />
      </main>
    </div>
  );
}
