"use client";

import { useState } from "react";
import Link from "next/link";
import Logo from "@/components/Logo";
import { api, ApiError } from "@/lib/api";

/** П-5. «Забули пароль?»: пошта → лист із посиланням. Відповідь однакова, чи є така пошта на платформі, чи ні. */
export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ detail: string }>("auth/password-reset", { method: "POST", body: { email } });
      setSent(r.detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Немає зв’язку із сервером.");
    }
    setBusy(false);
  }

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 px-4 py-10">
      <Link href="/" aria-label="Шлях — на головну"><Logo size={30} /></Link>
      {sent ? (
        <section className="sheet w-full max-w-sm text-[14px]" aria-live="polite">
          <h1 className="text-[15px] font-semibold">Перевірте пошту</h1>
          <p className="mt-2 text-neutral-700">{sent}</p>
          <p className="mt-2 text-[12px] text-quiet">Посилання діє 3 доби й спрацює лише один раз.</p>
          <p className="mt-4 text-[13px]"><Link href="/login">← Повернутися до входу</Link></p>
        </section>
      ) : (
        <form className="sheet flex w-full max-w-sm flex-col gap-3" onSubmit={submit}>
          <div>
            <h1 className="text-[15px] font-semibold">Відновлення пароля</h1>
            <p className="mt-1 text-[12px] text-quiet">
              Вкажіть пошту, з якою входите в кабінет. Надішлемо лист із посиланням, щоб задати новий пароль.
            </p>
          </div>
          <label className="flex flex-col gap-1">
            <span className="label">Пошта</span>
            <input className="field" type="email" autoComplete="username" required value={email}
              onChange={(e) => setEmail(e.target.value)} />
          </label>
          {error && <p role="alert" className="text-[12px] text-red-700">{error}</p>}
          <div className="flex items-center gap-3">
            <button className="btn" disabled={busy}>{busy ? "Надсилаємо…" : "Надіслати посилання"}</button>
            <Link href="/login" className="text-[12px]">Згадали пароль?</Link>
          </div>
        </form>
      )}
    </main>
  );
}
