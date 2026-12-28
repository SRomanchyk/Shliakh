import type { Metadata } from "next";
import DriverLoginView from "@/views/DriverLoginView";

export const metadata: Metadata = { title: "Вхід для водія — Шлях" };

// Вхід водія за номером телефону й кодом з SMS (П-5)
export default function Page() {
  return <DriverLoginView />;
}
