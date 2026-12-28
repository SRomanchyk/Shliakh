"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "./api";
import type { Company, Me, Membership } from "./types";

type Session = {
  me: Me;
  membership: Membership;
  company: Company;
  logout: () => Promise<void>;
};

const SessionContext = createContext<Session | null>(null);

/** Хто увійшов і в якій компанії працює (одна людина — одна компанія). Без входу — сторінка входу. */
export function SessionProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    api<Me>("me")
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
    return me && membership ? { me, membership, company: membership.company, logout } : null;
  }, [me, logout]);

  if (problem) return <p className="p-6 text-sm text-red-700">{problem}</p>;
  if (me && me.memberships.length === 0) {
    return (
      <div className="p-6 text-sm">
        <p className="font-medium">Ви ввійшли як {me.email}.</p>
        <p className="mt-2">
          {(me as Me & { notice?: string }).notice || "Ви не працюєте в жодній компанії на платформі."}
        </p>
        <p className="mt-2 text-neutral-600">
          Оператор платформи працює в адмінці: http://127.0.0.1:8000/admin/
        </p>
        <button className="btn mt-4" onClick={logout}>Вийти</button>
      </div>
    );
  }
  if (!value) return <p className="p-6 text-sm text-neutral-500">Завантаження…</p>;
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession поза SessionProvider");
  return s;
}
