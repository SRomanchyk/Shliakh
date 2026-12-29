"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import Logo from "@/components/Logo";
import { loadDriverToken } from "@/lib/driverSession";

const TOKEN_RE = /^[A-Za-z0-9_-]{1,64}$/;

/** /d/ — вхід із головного екрана чи зі сповіщення: до «Моїх рейсів» за збереженим на телефоні посиланням.
 *  Немає збереженого — посилання з маніфесту (?t=…, iPhone); немає й його — сторінка входу водія /driver. */
export default function DriverLauncher() {
  const router = useRouter();
  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("t") ?? "";
    const token = loadDriverToken() || (TOKEN_RE.test(fromUrl) ? fromUrl : "");
    router.replace(token ? `/d/${token}` : "/driver");
  }, [router]);
  return (
    <main className="mx-auto max-w-md p-4 text-[15px]">
      <Logo size={28} />
      <p className="mt-6 text-quiet">Відкриваємо ваші рейси…</p>
    </main>
  );
}
