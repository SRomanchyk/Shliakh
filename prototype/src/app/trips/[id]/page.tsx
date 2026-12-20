import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import Sidebar from "@/components/Sidebar";
import TripDetails from "@/components/TripDetails";

export const metadata: Metadata = { title: "Картка рейсу — Шлях" };

export default function TripPage({ params }: PageProps<"/trips/[id]">) {
  return (
    <div className="flex min-h-screen flex-col bg-neutral-50 text-neutral-900 md:flex-row">
      <Sidebar active="Мої рейси" />
      <main className="min-w-0 flex-1 px-5 py-8 md:px-10">
        <Link href="/customer" className="text-sm font-semibold text-teal-800 hover:underline">
          ← Мої рейси
        </Link>
        <Suspense fallback={<p className="mt-8 text-neutral-600">Завантаження…</p>}>
          {params.then(({ id }) => (
            <TripDetails id={id} />
          ))}
        </Suspense>
      </main>
    </div>
  );
}
