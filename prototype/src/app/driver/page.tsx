import type { Metadata } from "next";
import DriverApp from "@/components/DriverApp";

export const metadata: Metadata = { title: "Застосунок водія — Шлях" };

export default function DriverPage() {
  return (
    <div className="min-h-screen bg-neutral-300 text-neutral-900">
      <DriverApp />
    </div>
  );
}
