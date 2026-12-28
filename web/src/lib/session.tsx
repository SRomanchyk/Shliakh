"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "./api";
import type { Company, Me, Membership } from "./types";

/** Поля відповіді /api/me, які додав сервер для блокування (ОП-2). */
type MeWithNotice = Me & {
  notice?: string;
  company_blocked?: { at: string; reason: string } | null;
  /** false — людина сама зареєструвала компанію й ще не відкрила посилання з листа (П-4). */
  email_verified?: boolean;
};

type Session = {
  me: Me;
  membership: Membership;
  company: Company;
  /** Компанію заблоковано оператором: кабінет лише для перегляду, сервер відхиляє будь-які зміни. */
  blocked: { at: string; reason: string } | null;
  logout: () => Promise<void>;
};

const SessionContext = createContext<Session | null>(null);

/** Хто увійшов і в якій компанії працює (одна людина — одна компанія). Без входу — сторінка входу. */
export function SessionProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<MeWithNotice | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    api<MeWithNotice>("me")
      .then(setMe)
      .catch((e) => {
        if (e instanceof ApiError && (e.status === 401 || e.status === 403)) router.replace("/login");
        else setProblem("Сервер не відповідає. Перевірте, що Django запущено (manage.py runserver).");
      });
  }, [router]);

  const logout = useCallback(async () => {
    await api("auth/logout", { method: "POST" });
    router.replace("/login");
  }, [router]);

  const value = useMemo(() => {
    const membership = me?.memberships[0];
    return me && membership
      ? { me, membership, company: membership.company, blocked: me.company_blocked ?? null, logout }
      : null;
  }, [me, logout]);

  if (problem) return <p className="p-6 text-sm text-red-700">{problem}</p>;
  if (me && me.memberships.length === 0) {
    return (
      <div className="p-6 text-sm">
        <p className="font-medium">Ви ввійшли як {me.email}.</p>
        <p className="mt-2">
          {me.notice || "Ви не працюєте в жодній компанії на платформі."}
        </p>
        <p className="mt-2 text-neutral-600">
          Оператор платформи працює в адмінці: http://127.0.0.1:8000/admin/
        </p>
        <button className="btn mt-4" onClick={logout}>Вийти</button>
      </div>
    );
  }
  if (!value) return <p className="p-6 text-sm text-neutral-500">Завантаження…</p>;
  return (
    <SessionContext.Provider value={value}>
      {me?.email_verified === false && <VerifyEmailBanner email={me.email} />}
      {value.blocked && (
        <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-sm text-red-900">
          {me?.notice}
        </p>
      )}
      {children}
    </SessionContext.Provider>
  );
}

export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession поза SessionProvider");
  return s;
}

/* --- Що компанії дозволено робити в кабінеті (ОП-2, рішення 28.12 п. 6) --------------------------- */

export const BLOCKED_HINT = "Компанію заблоковано — лише перегляд";
export const NOT_ACCREDITED_HINT = "Доступно після акредитації";

type Access = {
  /** Можна змінювати свої дані (автопарк, точки, реквізити, колеги) і робити кроки рейсу. */
  canWrite: boolean;
  /** Можна торгувати: публікувати замовлення, подавати й приймати пропозиції, підписувати договори. */
  canTrade: boolean;
  /** Чому не можна змінювати (null — можна). */
  writeHint: string | null;
  /** Чому не можна торгувати (null — можна). */
  tradeHint: string | null;
};

/** Одна перевірка для всіх кнопок: заблокована компанія лише переглядає, до акредитації — не торгує.
 * Сервер однаково відхилить заборонену дію; тут — щоб не показувати марних кнопок. */
export function useAccess(): Access {
  const { blocked, company } = useSession();
  const writeHint = blocked ? BLOCKED_HINT : null;
  const tradeHint = writeHint ?? (company.accreditation === 0 ? NOT_ACCREDITED_HINT : null);
  return { canWrite: !writeHint, canTrade: !tradeHint, writeHint, tradeHint };
}

/** Показати кнопку дії лише тоді, коли її можна виконати; інакше — тиху підказку чому.
 * trade — дія торгівлі (потрібна акредитація); hide — нічого не показувати замість кнопки. */
export function CanDo({ trade = false, hide = false, children }: { trade?: boolean; hide?: boolean; children: React.ReactNode }) {
  const a = useAccess();
  const hint = trade ? a.tradeHint : a.writeHint;
  if (!hint) return <>{children}</>;
  if (hide) return null;
  return (
    <span className="inline-flex items-center gap-1 text-[12px] text-quiet" title={hint}>
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
        <rect x="5" y="11" width="14" height="10" rx="2" />
        <path d="M8 11V7a4 4 0 0 1 8 0v4" />
      </svg>
      {hint}
    </span>
  );
}

/** Банер, поки пошту не підтверджено: кабінетом користуватись можна, але оператор не акредитує компанію. */
function VerifyEmailBanner({ email }: { email: string }) {
  const [state, setState] = useState<{ busy: boolean; text: string | null; error: boolean }>({
    busy: false,
    text: null,
    error: false,
  });

  async function resend() {
    setState({ busy: true, text: null, error: false });
    try {
      await api("auth/verify-email/resend", { method: "POST" });
      setState({ busy: false, text: `Надіслали новий лист на ${email}.`, error: false });
    } catch (e) {
      setState({ busy: false, text: e instanceof ApiError ? e.message : "Немає зв’язку із сервером.", error: true });
    }
  }

  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-950">
      <span>
        <b>Підтвердьте пошту</b> — лист із посиланням надіслано на {email}. До підтвердження оператор не акредитує
        компанію.
      </span>
      <button type="button" className="btn-secondary" disabled={state.busy} onClick={resend}>
        {state.busy ? "Надсилаємо…" : "Надіслати ще раз"}
      </button>
      {state.text && <span className={state.error ? "text-red-700" : "text-teal-dark"}>{state.text}</span>}
    </div>
  );
}
