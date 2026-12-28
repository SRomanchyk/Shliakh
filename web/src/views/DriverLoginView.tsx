"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Logo from "@/components/Logo";
import { api, ApiError } from "@/lib/api";
import { loadDriverToken, saveDriverToken } from "@/lib/driverSession";

const RESEND_AFTER_S = 60;

/** П-5. Вхід водія: номер телефону → код з SMS → «Мої рейси» (/d/<посилання>). Мобільна сторінка. */
export default function DriverLoginView() {
  const router = useRouter();
  const [step, setStep] = useState<"phone" | "code">("phone");
  const [phone, setPhone] = useState("+380");
  const [code, setCode] = useState("");
  const [info, setInfo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sentAt, setSentAt] = useState(0);
  const [now, setNow] = useState(0);

  // Уже входив на цьому телефоні — одразу до рейсів
  useEffect(() => {
    const token = loadDriverToken();
    if (token) router.replace(`/d/${token}`);
  }, [router]);

  // Відлік до «Надіслати ще раз»
  useEffect(() => {
    if (!sentAt) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [sentAt]);
  const wait = sentAt ? Math.max(0, RESEND_AFTER_S - Math.floor(((now || sentAt) - sentAt) / 1000)) : 0;

  async function requestCode() {
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ phone: string; detail: string }>("driver-login/request", { method: "POST", body: { phone } });
      setPhone(r.phone);
      setInfo(r.detail);
      setCode("");
      setStep("code");
      const t = Date.now();
      setSentAt(t);
      setNow(t);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером. Перевірте інтернет.");
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ path: string }>("driver-login/verify", { method: "POST", body: { phone, code } });
      saveDriverToken(r.path.replace(/^\/d\//, ""));
      router.replace(r.path);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Немає зв’язку із сервером. Перевірте інтернет.");
      setBusy(false);
    }
  }

  const big = "flex h-14 w-full items-center justify-center rounded-lg text-[17px] font-semibold disabled:opacity-50";
  const input = "h-14 w-full rounded-lg border border-edge bg-white px-3 text-[20px] tracking-wide";

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col bg-page text-[15px]">
      <header className="bg-plum px-4 py-3 text-white">
        <Logo light size={24} />
      </header>
      <div className="flex flex-col gap-4 p-4">
        <h1 className="text-[20px] font-semibold">Вхід для водія</h1>

        {step === "phone" ? (
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              requestCode();
            }}
          >
            <label className="flex flex-col gap-1">
              <span className="text-[14px]">Ваш номер телефону</span>
              <input className={input} type="tel" inputMode="tel" autoComplete="tel" required value={phone}
                onChange={(e) => setPhone(e.target.value)} placeholder="+380 67 123 45 67" />
            </label>
            <p className="text-[13px] text-quiet">Той самий номер, що записав диспетчер у вашій картці водія. Прийде SMS з кодом.</p>
            {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">{error}</p>}
            <button className={`${big} bg-plum text-white`} disabled={busy}>Отримати код</button>
          </form>
        ) : (
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              verify();
            }}
          >
            {info && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-emerald-900">{info}</p>}
            <label className="flex flex-col gap-1">
              <span className="text-[14px]">Код з SMS на {phone}</span>
              <input className={`${input} text-center tracking-[0.4em]`} inputMode="numeric" autoComplete="one-time-code"
                pattern="[0-9]{6}" maxLength={6} required autoFocus value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} placeholder="••••••" />
            </label>
            {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">{error}</p>}
            <button className={`${big} bg-plum text-white`} disabled={busy || code.length !== 6}>Увійти</button>
            <button type="button" className={`${big} border border-edge bg-white text-neutral-900`} disabled={busy || wait > 0}
              onClick={requestCode}>
              {wait > 0 ? `Надіслати код ще раз (через ${wait} с)` : "Надіслати код ще раз"}
            </button>
            <button type="button" className="h-11 text-[15px] text-plum underline" onClick={() => {
              setStep("phone");
              setError(null);
            }}>
              Змінити номер
            </button>
          </form>
        )}

        <p className="border-t border-line pt-3 text-[13px] text-quiet">
          Не приходить SMS? Попросіть диспетчера надіслати вам особисте посилання — за ним теж можна увійти.
        </p>
      </div>
    </main>
  );
}
