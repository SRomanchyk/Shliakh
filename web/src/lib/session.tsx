"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "./api";
import type { Company, Me, Membership } from "./types";

type Session = {
  me: Me;
  membership: Membership;
  company: Company;
  switchCompany: (id: number) => void;
  logout: () => Promise<void>;
};

const SessionContext = createContext<Session | null>(null);
const STORAGE_KEY = "shliakh.company";

/** Хто увійшов і від імені якої компанії працює. Без входу — перехід на сторінку входу. */
export function SessionProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [companyId, setCompanyId] = useState<number | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    api<Me>("me")
      .then((data) => {
        setMe(data);
        const saved = Number(localStorage.getItem(STORAGE_KEY));
        const ids = data.memberships.map((m) => m.company.id);
        setCompanyId(ids.includes(saved) ? saved : (ids[0] ?? null));
      })
      .catch((e) => {
        if (e instanceof ApiError && (e.status === 401 || e.status === 403)) router.replace("/login");
        else setProblem("Сервер не відповідає. Перевірте, що Django запущено (manage.py runserver).");
      });
  }, [router]);

  const switchCompany = useCallback((id: number) => {
    localStorage.setItem(STORAGE_KEY, String(id));
    setCompanyId(id);
  }, []);

  const logout = useCallback(async () => {
    await api("auth/logout", { method: "POST" });
    router.replace("/login");
  }, [router]);

  const value = useMemo(() => {
    const membership = me?.memberships.find((m) => m.company.id === companyId);
    return me && membership ? { me, membership, company: membership.company, switchCompany, logout } : null;
  }, [me, companyId, switchCompany, logout]);

  if (problem) return <p className="p-6 text-sm text-red-700">{problem}</p>;
  if (me && me.memberships.length === 0) {
    return (
      <div className="p-6 text-sm">
        <p>Ви ввійшли як {me.email}, але не працюєте в жодній компанії на платформі.</p>
        <p className="mt-2 text-neutral-600">Оператор платформи працює в адмінці: http://127.0.0.1:8000/admin/</p>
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
