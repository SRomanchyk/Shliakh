"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Logo from "@/components/Logo";
import PublicTrackMap from "@/components/PublicTrackMap";
import { Badge } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import type { PublicTracking } from "@/lib/types";

const REFRESH_MS = 60_000; // як і раніше: оновлення раз на хвилину

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="sheet p-3">
      <div className="text-[12px] text-quiet">{label}</div>
      <div className="mt-0.5 text-[15px] font-semibold break-words">{children}</div>
    </div>
  );
}

function Header() {
  return (
    <header className="bg-plum text-white">
      <div className="mx-auto flex h-10 max-w-5xl items-center gap-3 px-3">
        <Logo light size={20} />
        <span className="text-[12px] text-white/80">трекінг рейсу</span>
      </div>
    </header>
  );
}

/** П-6. Рейс за посиланням без реєстрації: машина на карті, ETA, статус.
 *  Без цін, телефонів і персональних даних водія — лише те, що потрібно складу. */
export default function PublicTrackingView() {
  const { token } = useParams<{ token: string }>();
  const [data, setData] = useState<PublicTracking | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Посилання не діє (відкликали або минуло 3 дні після доставки): дані рейсу більше не показуємо
  const [closed, setClosed] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const d = await api<PublicTracking>(`tracking/${encodeURIComponent(token)}`);
        if (alive) {
          setData(d);
          setError(null);
        }
      } catch (e) {
        if (!alive) return;
        // Посилання закрито — ховаємо дані й більше не питаємо сервер
        if (e instanceof ApiError && (e.status === 404 || e.status === 410)) {
          setData(null);
          setClosed(e.message || "Посилання не діє. Попросіть нове посилання у відправника чи одержувача.");
          window.clearInterval(timer);
          return;
        }
        // Немає мережі — лишаємо показані дані й пробуємо наступного разу
        setError((prev) => prev ?? "Немає зв’язку із сервером. Спробуємо ще раз за хвилину.");
      }
    };
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [token]);

  if (closed) {
    return (
      <>
        <Header />
        <main className="mx-auto max-w-5xl p-4">
          <section role="status" className="sheet flex flex-col gap-1">
            <h1 className="text-[17px] font-semibold text-plum">Посилання більше не діє</h1>
            <p>{closed}</p>
          </section>
        </main>
      </>
    );
  }

  if (!data) {
    return (
      <>
        <Header />
        <main className="mx-auto max-w-5xl p-4">
          {error ? <p role="alert" className="sheet text-red-700">{error}</p> : <p className="text-quiet">Завантаження…</p>}
        </main>
      </>
    );
  }

  return (
    <>
      <title>{`ТТН № ${data.ttn} — Шлях`}</title>
      <Header />
      <main className="mx-auto flex max-w-5xl flex-col gap-3 p-3 md:p-4">
        <section className="sheet flex flex-wrap items-start gap-3">
          <div className="min-w-0 flex-1">
            <div className="text-[12px] text-quiet">ТТН № {data.ttn}</div>
            <h1 className="text-[17px] font-semibold text-plum">{data.cargo}</h1>
            <div className="text-quiet">{data.from.name} → {data.to.name}</div>
          </div>
          <Badge code={data.status}>{data.status_label}</Badge>
        </section>

        {error && <p role="status" className="text-[12px] text-amber-800">{error}</p>}

        <section className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="Очікуване прибуття">{data.eta ?? "—"}</Stat>
          <Stat label="Залишилось">{data.remaining_km != null ? `${data.remaining_km} км` : "—"}</Stat>
          <Stat label="Тягач / причіп">{data.tractor} / {data.trailer}</Stat>
          <Stat label="Перевізник">{data.carrier}</Stat>
        </section>

        <section className="sheet p-2">
          <PublicTrackMap data={data} />
          {!data.visible && (
            <p className="mt-2 px-1 text-[12px] text-quiet">
              Машину видно на карті лише під час рейсу: від прибуття на завантаження до вивантаження.
            </p>
          )}
        </section>

        <section className="sheet">
          <h2 className="mb-2 text-[13px] font-semibold text-plum">Етапи</h2>
          <ul className="flex flex-col gap-1">
            {data.events.length ? (
              data.events.map((e, i) => (
                <li key={i}>
                  <span className="mr-2 text-quiet tabular-nums">{e.at}</span>
                  {e.text}
                </li>
              ))
            ) : (
              <li className="text-quiet">Рейс ще не розпочато</li>
            )}
          </ul>
          <p className="mt-2 text-[12px] text-quiet">Пункт розвантаження: {data.to.address}</p>
        </section>

        <p className="text-center text-[11px] text-quiet">Сторінка оновлюється щохвилини.</p>
      </main>
    </>
  );
}
