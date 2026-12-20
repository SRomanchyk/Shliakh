import type { Metadata } from "next";
import Link from "next/link";
import Sidebar from "@/components/Sidebar";
import NewRequestForm from "@/components/NewRequestForm";

export const metadata: Metadata = { title: "Нова заявка — Шлях" };

export default function NewRequestPage() {
  return (
    <div className="flex min-h-screen flex-col bg-neutral-50 text-neutral-900 md:flex-row">
      <Sidebar active="Нова заявка" />
      <main className="min-w-0 flex-1 px-5 py-8 md:px-10">
        <Link href="/customer" className="text-sm font-semibold text-teal-800 hover:underline">
          ← Мої рейси
        </Link>
        <h1 className="mt-2 text-3xl font-extrabold tracking-tight md:text-4xl">Нова заявка на перевезення</h1>
        <NewRequestForm />
      </main>
    </div>
  );
}
