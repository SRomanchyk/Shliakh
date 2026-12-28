"use client";

import { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Logo from "@/components/Logo";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";

type Invite = {
  company: string;
  email: string;
  position_display: string;
  invited_by: string;
  expires_at: string;
  /** Уже є обліковий запис без компанії: підтверджує запрошення своїм паролем. */
  existing_account?: boolean;
};

/** Прийняття запрошення колеги: ім'я, прізвище й пароль (або пароль наявного облікового запису) → одразу в кабінет компанії. */
export default function InviteView() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const { data, error } = useApi<Invite>(`invite/${token}`);
  const [form, setForm] = useState({ first_name: "", last_name: "", password: "", password2: "" });
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setProblem(null);
    setErrors({});
    if (!data?.existing_account && form.password !== form.password2) {
      setErrors({ password2: ["Паролі не збігаються."] });
      return;
    }
    setBusy(true);
    try {
      const { first_name, last_name, password } = form;
      await api(`invite/${token}/accept`, { method: "POST", body: { first_name, last_name, password } });
      router.replace("/cabinet");
    } catch (err) {
      if (err instanceof ApiError) {
        const d = err.data as { errors?: Record<string, string[]> } | undefined;
        if (d?.errors) setErrors(d.errors);
        else setProblem(err.message);
      } else setProblem("Немає зв’язку із сервером.");
      setBusy(false);
    }
  }

  const hint = (k: string) =>
    errors[k]?.map((m) => <span key={m} className="block text-[12px] text-red-700">{m}</span>);

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 px-4 py-10">
      <Logo size={30} />
      {error ? (
        <div className="sheet max-w-sm text-sm">
          <h1 className="mb-2 text-[15px] font-semibold">Запрошення не діє</h1>
          <p>{error.status === 404 ? error.message : "Сервер не відповідає. Спробуйте пізніше."}</p>
        </div>
      ) : !data ? (
        <p className="text-quiet">Завантаження…</p>
      ) : (
        <form onSubmit={submit} className="sheet flex w-full max-w-sm flex-col gap-3">
          <div>
            <h1 className="text-[15px] font-semibold">Запрошення в кабінет компанії</h1>
            <p className="mt-1 text-[13px]">
              {data.invited_by ? `${data.invited_by} запрошує вас` : "Вас запрошено"} працювати в кабінеті{" "}
              <b>{data.company}</b> на посаді «{data.position_display.toLowerCase()}».
            </p>
            <p className="mt-1 text-[12px] text-quiet">Діє до {fmtDateTime(data.expires_at, true)}</p>
          </div>
          <label className="flex flex-col gap-1">
            <span className="label">Пошта (логін)</span>
            <input className="field" type="email" autoComplete="username" value={data.email} readOnly />
          </label>
          {data.existing_account ? (
            <>
              <p className="text-[12px] text-quiet">
                На платформі вже є ваш обліковий запис із цією поштою. Введіть свій пароль, щоб приєднатися до компанії.
              </p>
              <label className="flex flex-col gap-1">
                <span className="label">Ваш пароль</span>
                <input className="field" type="password" autoComplete="current-password" required value={form.password} onChange={set("password")} />
                {hint("password")}
              </label>
            </>
          ) : (
            <>
              <label className="flex flex-col gap-1">
                <span className="label">Ім’я</span>
                <input className="field" autoComplete="given-name" required maxLength={150} value={form.first_name} onChange={set("first_name")} />
                {hint("first_name")}
              </label>
              <label className="flex flex-col gap-1">
                <span className="label">Прізвище</span>
                <input className="field" autoComplete="family-name" required maxLength={150} value={form.last_name} onChange={set("last_name")} />
                {hint("last_name")}
              </label>
              <label className="flex flex-col gap-1">
                <span className="label">Пароль</span>
                <input className="field" type="password" autoComplete="new-password" required value={form.password} onChange={set("password")} />
                <span className="text-[11px] text-quiet">Щонайменше 8 символів; не лише цифри й не схожий на пошту чи ім’я.</span>
                {hint("password")}
              </label>
              <label className="flex flex-col gap-1">
                <span className="label">Пароль ще раз</span>
                <input className="field" type="password" autoComplete="new-password" required value={form.password2} onChange={set("password2")} />
                {hint("password2")}
              </label>
            </>
          )}
          {problem && <p role="alert" className="text-[12px] text-red-700">{problem}</p>}
          <button className="btn" disabled={busy}>Прийняти й увійти</button>
        </form>
      )}
    </main>
  );
}
