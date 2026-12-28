"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import Logo from "@/components/Logo";
import { api, ApiError, useApi } from "@/lib/api";

type Errors = Record<string, string[]>;

/** П-5. Новий пароль за посиланням із листа: двічі, перевірка правилами сервера.
 *  Після зміни всі інші входи в кабінет із цим обліковим записом завершуються. */
export default function ResetPasswordView() {
  const { token } = useParams<{ token: string }>();
  const { data, error } = useApi<{ email: string }>(`auth/password-reset/check?token=${encodeURIComponent(token)}`);
  const [form, setForm] = useState({ password: "", password2: "" });
  const [errors, setErrors] = useState<Errors>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setProblem(null);
    if (form.password !== form.password2) {
      setErrors({ password2: ["Паролі не збігаються."] });
      return;
    }
    setErrors({});
    setBusy(true);
    try {
      await api("auth/password-reset/confirm", { method: "POST", body: { token, ...form } });
      setDone(true);
    } catch (err) {
      if (err instanceof ApiError) {
        const d = err.data as { errors?: Errors } | undefined;
        if (d?.errors) setErrors(d.errors);
        else setProblem(err.message);
      } else setProblem("Немає зв’язку із сервером.");
    }
    setBusy(false);
  }

  const hint = (k: string) =>
    errors[k]?.map((m) => <span key={m} className="block text-[12px] text-red-700">{m}</span>);

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 px-4 py-10">
      <Link href="/" aria-label="Шлях — на головну"><Logo size={30} /></Link>
      {done ? (
        <section className="sheet w-full max-w-sm text-[14px]" aria-live="polite">
          <h1 className="text-[15px] font-semibold text-plum">Пароль змінено</h1>
          <p className="mt-2 text-neutral-700">
            Увійдіть з новим паролем. Якщо кабінет був відкритий на іншому пристрої, там доведеться ввійти знову.
          </p>
          <Link href="/login" className="btn mt-4 h-9 px-4">Увійти</Link>
        </section>
      ) : error ? (
        <section className="sheet w-full max-w-sm text-[14px]">
          <h1 className="text-[15px] font-semibold text-red-800">Посилання не діє</h1>
          <p className="mt-2 text-neutral-700">
            {error.status === 400 || error.status === 429 ? error.message : "Сервер не відповідає. Спробуйте пізніше."}
          </p>
          <Link href="/forgot-password" className="btn mt-4 h-9 px-4">Отримати нове посилання</Link>
        </section>
      ) : !data ? (
        <p className="text-quiet">Перевіряємо посилання…</p>
      ) : (
        <form onSubmit={submit} className="sheet flex w-full max-w-sm flex-col gap-3">
          <h1 className="text-[15px] font-semibold">Новий пароль</h1>
          <label className="flex flex-col gap-1">
            <span className="label">Пошта (логін)</span>
            <input className="field" type="email" autoComplete="username" value={data.email} readOnly />
          </label>
          <label className="flex flex-col gap-1">
            <span className="label">Новий пароль</span>
            <input className="field" type="password" autoComplete="new-password" required value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })} />
            <span className="text-[11px] text-quiet">Щонайменше 8 символів; не лише цифри й не схожий на пошту чи ім’я.</span>
            {hint("password")}
          </label>
          <label className="flex flex-col gap-1">
            <span className="label">Пароль ще раз</span>
            <input className="field" type="password" autoComplete="new-password" required value={form.password2}
              onChange={(e) => setForm({ ...form, password2: e.target.value })} />
            {hint("password2")}
          </label>
          {problem && <p role="alert" className="text-[12px] text-red-700">{problem}</p>}
          <button className="btn" disabled={busy}>{busy ? "Зберігаємо…" : "Зберегти пароль"}</button>
        </form>
      )}
    </main>
  );
}
