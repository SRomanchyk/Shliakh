"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import Logo from "@/components/Logo";
import { api, ApiError } from "@/lib/api";

type Result =
  | { kind: "ok"; email: string; already: boolean }
  | { kind: "error"; text: string; expired: boolean };

/** Посилання з листа після реєстрації (П-4): позначає пошту підтвердженою. Входити для цього не потрібно. */
export default function VerifyEmailView() {
  const { token } = useParams<{ token: string }>();
  const [result, setResult] = useState<Result | null>(null);
  const sent = useRef(false); // у режимі розробки React запускає ефект двічі — запит лише один

  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    api<{ email: string; already: boolean }>("auth/verify-email", { method: "POST", body: { token } })
      .then((r) => setResult({ kind: "ok", email: r.email, already: r.already }))
      .catch((e) => {
        const data = e instanceof ApiError ? (e.data as { expired?: boolean } | undefined) : undefined;
        setResult({
          kind: "error",
          text: e instanceof ApiError ? e.message : "Немає зв’язку із сервером. Спробуйте відкрити посилання пізніше.",
          expired: Boolean(data?.expired),
        });
      });
  }, [token]);

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 px-4 py-10">
      <Link href="/" aria-label="Шлях — на головну"><Logo size={30} /></Link>
      <section className="sheet w-full max-w-md text-[14px]" aria-live="polite">
        {!result ? (
          <p className="text-quiet">Перевіряємо посилання…</p>
        ) : result.kind === "ok" ? (
          <>
            <h1 className="text-[17px] font-semibold text-plum">
              {result.already ? "Пошту вже підтверджено" : "Пошту підтверджено"}
            </h1>
            <p className="mt-2 text-neutral-700">
              Дякуємо! Адреса <b>{result.email}</b> — ваша. Тепер оператор зможе акредитувати компанію, щойно перевірить
              документи.
            </p>
            <Link href="/cabinet" className="btn mt-4 h-9 px-4">Перейти в кабінет</Link>
          </>
        ) : (
          <>
            <h1 className="text-[17px] font-semibold text-red-800">
              {result.expired ? "Строк дії посилання минув" : "Посилання не спрацювало"}
            </h1>
            <p className="mt-2 text-neutral-700">{result.text}</p>
            <div className="mt-4 flex flex-wrap gap-3">
              <Link href="/login" className="btn h-9 px-4">Увійти в кабінет</Link>
            </div>
          </>
        )}
      </section>
    </main>
  );
}
