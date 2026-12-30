"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Logo from "@/components/Logo";
import { api, ApiError } from "@/lib/api";
import { nextFromLocation } from "@/lib/nextPath";
import type { DemoUser } from "@/lib/types";

/** П-5. Вхід для компаній: пошта й пароль (КЕП — пізніше). Демо-вхід — лише в режимі розробки. */
export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState<DemoUser[]>([]);

  useEffect(() => {
    api<DemoUser[]>("auth/demo-users").then(setDemo).catch(() => setDemo([]));
  }, []);

  async function enter(path: string, body: object) {
    setBusy(true);
    setError(null);
    try {
      await api(path, { method: "POST", body });
      router.replace(nextFromLocation() ?? "/cabinet"); // напр. назад до замовлення за посиланням
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером.");
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 px-4 py-10">
      <Link href="/" aria-label="Шлях — на головну"><Logo size={30} /></Link>
      <div className="grid w-full max-w-5xl items-start gap-4 md:grid-cols-[300px_1fr]">
        <form
          className="sheet flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            enter("auth/login", { email, password });
          }}
        >
          <h1 className="text-[15px] font-semibold">Вхід для компаній</h1>
          <label className="flex flex-col gap-1">
            <span className="label">Пошта</span>
            <input className="field" type="email" autoComplete="username" required value={email}
              onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="flex items-baseline justify-between gap-2">
              <span className="label">Пароль</span>
              <Link href="/forgot-password" className="text-[12px]">Забули пароль?</Link>
            </span>
            <input className="field" type="password" autoComplete="current-password" required value={password}
              onChange={(e) => setPassword(e.target.value)} />
          </label>
          {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
          <div className="flex items-center gap-3">
            <button className="btn" disabled={busy}>Увійти</button>
            <span className="text-[12px] text-quiet">Вхід через КЕП — незабаром</span>
          </div>
          <p className="border-t border-line pt-3 text-[12px] text-quiet">
            Компанія ще не на платформі? <Link href="/register" className="font-semibold">Зареєструвати компанію</Link>
          </p>
        </form>

        {demo.length > 0 && (
          <section className="sheet">
            <h2 className="text-[15px] font-semibold">Демо-вхід за роллю</h2>
            <p className="mt-1 text-[12px] text-quiet">Вигадані компанії для показу. Працює лише в режимі розробки.</p>
            <ul className="mt-3 grid gap-x-4 sm:grid-cols-2">
              {demo.map((u) => (
                <li key={u.email} className="border-b border-line">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => enter("auth/demo-login", { email: u.email })}
                    className="block w-full px-1 py-1.5 text-left hover:bg-teal-light"
                  >
                    <span className="block font-medium">{u.company}</span>
                    <span className="block text-[12px] text-quiet">
                      <span className="text-plum">{u.roles.join(", ")}</span> · {u.name}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </main>
  );
}
