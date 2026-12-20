"use client";

import { useState } from "react";
import { cities, delayReasons, driver, type Trip } from "@/data/demo";
import { useAllTrips } from "@/lib/demoStore";
import { arrived, loadedOrUnloaded, reportDelay, stageOf, ticketPhoto } from "@/lib/driverActions";

const stageText = {
  "to-loading": { title: "Їдьте на завантаження", hint: "Натисніть «Я на місці», коли заїдете на територію складу." },
  "at-loading": { title: "Ви на завантаженні", hint: "Сфотографуйте талон зважування, потім натисніть «Завантажено»." },
  "to-unloading": { title: "Їдьте до отримувача", hint: "Замовник і отримувач бачать вас на карті. Натисніть «Я на місці» після приїзду." },
  "at-unloading": { title: "Ви на вивантаженні", hint: "Сфотографуйте талон зважування, потім натисніть «Вивантажено»." },
  done: { title: "Рейс завершено", hint: "Документи підписано, перевізник отримає оплату. Дякуємо!" },
};

export default function DriverApp() {
  const all = useAllTrips();
  const mine = all.filter((t) => t.status === "Завантаження" || t.status === "В дорозі" || t.driverStage === "done");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const trip = mine.find((t) => t.id === selectedId) ?? mine[0];

  return (
    <div className="mx-auto flex min-h-screen w-full max-w-[420px] flex-col bg-white shadow-xl">
      <header className="bg-neutral-900 px-5 pt-5 pb-4 text-white">
        <div className="flex items-center justify-between gap-3">
          <div>
            <div className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-300">Шлях · водій</div>
            <div className="mt-0.5 text-lg font-bold">{driver.name}</div>
          </div>
          <span className="rounded-full bg-white/10 px-3 py-1 text-sm font-semibold">{driver.plate}</span>
        </div>
        {mine.length > 1 && (
          <div role="group" aria-label="Мої рейси" className="mt-4 flex gap-2 overflow-x-auto">
            {mine.map((t) => (
              <button
                key={t.id}
                type="button"
                aria-pressed={t.id === trip?.id}
                onClick={() => setSelectedId(t.id)}
                className={`min-h-10 shrink-0 rounded-full px-4 text-sm font-semibold ${
                  t.id === trip?.id ? "bg-teal-400 text-neutral-900" : "bg-white/10 text-white hover:bg-white/20"
                }`}
              >
                №{t.id} · {t.to}
              </button>
            ))}
          </div>
        )}
      </header>

      {trip ? <TripPanel key={trip.id} trip={trip} /> : (
        <p className="p-6 text-neutral-600">Активних рейсів немає. Рейс з’явиться тут після підписання договору-заявки.</p>
      )}

      <p className="mt-auto px-5 py-4 text-center text-xs text-neutral-500">
        Геолокація передається лише під час активного рейсу · прототип
      </p>
    </div>
  );
}

function TripPanel({ trip }: { trip: Trip }) {
  const stage = stageOf(trip)!;
  const [delayOpen, setDelayOpen] = useState(false);
  const [reason, setReason] = useState(delayReasons[0]);
  const [minutes, setMinutes] = useState(30);

  const unloadingSide = stage === "to-unloading" || stage === "at-unloading" || stage === "done";
  const cityName = unloadingSide ? trip.to : trip.from;
  const city = cities.find((c) => c.name === cityName);
  const place = unloadingSide ? `${trip.to}, склад отримувача` : `${trip.from}, склад відправника`;
  const slot = unloadingSide ? `Рампа 4 · ${trip.arrival}` : "Рампа 2 · сьогодні 07:00–10:00";

  const atPoint = stage === "at-loading" || stage === "at-unloading";
  const hasTicket = stage === "at-loading" ? !!trip.ticketLoading : stage === "at-unloading" ? !!trip.ticketUnloading : false;

  const canArrive = stage === "to-loading" || stage === "to-unloading";
  const canPhoto = atPoint && !hasTicket;
  const canFinish = atPoint && hasTicket;
  const finishLabel = unloadingSide ? "Вивантажено" : "Завантажено";

  const btn = (enabled: boolean, next: boolean) =>
    `flex min-h-20 flex-col items-center justify-center gap-1 rounded-2xl px-3 text-center text-base font-bold transition-colors ${
      !enabled
        ? "cursor-not-allowed bg-neutral-100 text-neutral-400"
        : next
          ? "bg-teal-400 text-neutral-900 hover:bg-teal-300 ring-4 ring-teal-100"
          : "border-2 border-neutral-900 bg-white text-neutral-900 hover:bg-neutral-50"
    }`;

  return (
    <main className="flex flex-col gap-4 p-5">
      <section aria-labelledby="stage-title" className="rounded-2xl bg-neutral-50 p-4">
        <div className="text-xs font-semibold text-neutral-500">
          Рейс №{trip.id} · {trip.cargo}, {trip.weightT} т
        </div>
        <h1 id="stage-title" className="mt-1 text-2xl font-extrabold tracking-tight">{stageText[stage].title}</h1>
        <p className="mt-1 text-sm text-neutral-700">{stageText[stage].hint}</p>
        {stage !== "done" && (
          <div className="mt-4 rounded-xl bg-white p-4">
            <div className="font-semibold">{place}</div>
            <div className="mt-0.5 text-sm text-neutral-600">{slot}</div>
            {city && (
              <a
                href={`https://www.google.com/maps/dir/?api=1&destination=${city.lat},${city.lng}`}
                target="_blank"
                rel="noopener noreferrer"
                className="mt-3 inline-flex min-h-11 items-center gap-2 rounded-full bg-neutral-900 px-4 text-sm font-semibold text-white hover:bg-neutral-700"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="m3 11 19-9-9 19-2-8z" />
                </svg>
                Навігація
              </a>
            )}
          </div>
        )}
        {!!trip.delayMin && stage !== "done" && (
          <p className="mt-3 rounded-lg bg-amber-100 px-3 py-2 text-sm font-semibold text-amber-900">
            Повідомлено про затримку: {trip.delayMin} хв
          </p>
        )}
      </section>

      {stage !== "done" && (
        <div className="grid grid-cols-2 gap-3">
          <button type="button" disabled={!canArrive} onClick={() => arrived(trip)} className={btn(canArrive, canArrive)}>
            Я на місці
          </button>
          <button type="button" disabled={!canFinish} onClick={() => loadedOrUnloaded(trip)} className={btn(canFinish, canFinish)}>
            {finishLabel}
            {atPoint && !hasTicket && <span className="text-xs font-medium">спершу фото талону</span>}
          </button>
          <button type="button" disabled={!canPhoto} onClick={() => ticketPhoto(trip)} className={btn(canPhoto, canPhoto)}>
            {hasTicket ? "✓ Талон додано" : "Фото талону"}
          </button>
          <button
            type="button"
            aria-expanded={delayOpen}
            onClick={() => setDelayOpen((o) => !o)}
            className="flex min-h-20 items-center justify-center rounded-2xl border-2 border-amber-600 bg-white px-3 text-base font-bold text-amber-900 hover:bg-amber-50"
          >
            Затримка
          </button>
        </div>
      )}

      {delayOpen && stage !== "done" && (
        <section aria-labelledby="delay-title" className="rounded-2xl border border-amber-300 bg-amber-50 p-4">
          <h2 id="delay-title" className="font-bold">Повідомити про затримку</h2>
          <fieldset className="mt-3">
            <legend className="text-sm font-semibold text-neutral-700">Причина</legend>
            <div className="mt-2 flex flex-col gap-1">
              {delayReasons.map((r) => (
                <label key={r} className="flex min-h-10 items-center gap-3 text-[15px]">
                  <input type="radio" name="reason" checked={reason === r} onChange={() => setReason(r)} className="size-5 accent-teal-700" />
                  {r}
                </label>
              ))}
            </div>
          </fieldset>
          <fieldset className="mt-3">
            <legend className="text-sm font-semibold text-neutral-700">Наскільки</legend>
            <div className="mt-2 flex gap-2">
              {[30, 60, 120].map((m) => (
                <button
                  key={m}
                  type="button"
                  aria-pressed={minutes === m}
                  onClick={() => setMinutes(m)}
                  className={`min-h-11 flex-1 rounded-full text-sm font-semibold ${
                    minutes === m ? "bg-neutral-900 text-white" : "border border-neutral-300 bg-white"
                  }`}
                >
                  {m < 60 ? `${m} хв` : `${m / 60} год`}
                </button>
              ))}
            </div>
          </fieldset>
          <button
            type="button"
            onClick={() => {
              reportDelay(trip, reason, minutes);
              setDelayOpen(false);
            }}
            className="mt-4 min-h-12 w-full rounded-full bg-amber-500 font-bold text-neutral-900 hover:bg-amber-400"
          >
            Повідомити замовника
          </button>
        </section>
      )}

      {trip.events && trip.events.length > 0 && (
        <section aria-labelledby="hist-title">
          <h2 id="hist-title" className="text-sm font-semibold text-neutral-500">Історія рейсу</h2>
          <ul className="mt-2 flex flex-col gap-2 text-sm">
            {trip.events.slice(0, 4).map((e, i) => (
              <li key={i} className="flex gap-3">
                <span className="w-11 shrink-0 font-semibold text-neutral-500">{e.time}</span>
                <span className={e.kind === "warn" ? "text-amber-900" : "text-neutral-800"}>{e.text}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </main>
  );
}
