"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import Link from "next/link";
import TripMap from "@/components/TripMap";
import { carriers, formatUah } from "@/data/demo";
import { updateTrip, useTrip } from "@/lib/demoStore";
import { demoRoute, statusChipClass, statusRank, trackingOpen, tripDocuments, tripSteps } from "@/lib/tripView";

const TICK_MS = 2500;

const toneCls = {
  gray: "bg-neutral-100 text-neutral-700",
  wait: "bg-amber-100 text-amber-900",
  ok: "bg-teal-100 text-teal-900",
};

const subscribeNothing = () => () => {};

export default function TripDetails({ id }: { id: string }) {
  const trip = useTrip(id);
  const hydrated = useSyncExternalStore(subscribeNothing, () => true, () => false);

  if (!trip) {
    return hydrated ? (
      <div className="mt-8 rounded-2xl border border-neutral-200 bg-white p-8">
        <h1 className="text-2xl font-bold">Рейс №{id} не знайдено</h1>
        <p className="mt-2 text-neutral-600">Можливо, демо-дані скинули кнопкою «Скинути демо».</p>
        <Link href="/customer" className="mt-4 inline-block font-semibold text-teal-800 hover:underline">← До моїх рейсів</Link>
      </div>
    ) : (
      <p className="mt-8 text-neutral-600">Завантаження…</p>
    );
  }

  // key: якщо статус рейсу зміниться, рух авто почнеться заново з правильної точки
  return <TripView key={trip.id + trip.status} id={id} />;
}

function TripView({ id }: { id: string }) {
  const trip = useTrip(id)!;
  const route = demoRoute(trip);
  const last = route.length - 1;
  const rank = statusRank(trip.status);

  const startIndex =
    trip.status === "В дорозі" ? Math.round(last * (trip.simStart ?? 0.45)) : trip.status === "Доставлено" ? last : 0;
  const [simIndex, setSimIndex] = useState(startIndex);
  const atUnloading = trip.driverStage === "at-unloading";
  // Коли водій натиснув «Я на місці» біля отримувача, авто стоїть у кінцевій точці
  const index = atUnloading ? last : simIndex;

  // Демо-рух: авто просувається на одну точку маршруту кожні 2,5 секунди
  useEffect(() => {
    if (trip.status !== "В дорозі" || atUnloading) return;
    const timer = setInterval(() => setSimIndex((i) => Math.min(i + 1, last - 1)), TICK_MS);
    return () => clearInterval(timer);
  }, [trip.status, atUnloading, last]);

  const open = trackingOpen(trip.status);
  const delay = trip.status !== "Доставлено" ? trip.delayMin ?? 0 : 0;
  const remainingKm = Math.round(trip.distanceKm * (1 - index / last));
  const remainingMin = Math.round((remainingKm / 60) * 60) + delay;
  const steps = tripSteps(trip);
  const docs = tripDocuments(trip.status);
  const carrier = carriers.find((c) => c.name === trip.carrier);
  const commission = Math.round(trip.freightUah * 0.04);

  return (
    <>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <h1 className="text-3xl font-extrabold tracking-tight md:text-4xl">
          Рейс №{trip.id} · {trip.from} → {trip.to}
        </h1>
        <span className={`inline-flex h-8 items-center rounded-full px-3 text-sm font-semibold ${statusChipClass[trip.status]}`}>
          {trip.status}
        </span>
      </div>
      <p className="mt-2 text-neutral-600">
        {trip.cargo}, {trip.weightT} т · {trip.body} · {trip.distanceKm} км
      </p>

      {trip.status === "Підпис договору" && (
        <div className="mt-6 flex flex-wrap items-center gap-4 rounded-2xl bg-neutral-900 px-6 py-5 text-white">
          <div className="min-w-0 flex-1">
            <div className="text-xs font-semibold uppercase tracking-[0.14em] text-teal-300">Потрібна ваша дія</div>
            <div className="mt-1 text-lg font-bold">Підпишіть договір-заявку</div>
            <div className="text-sm text-neutral-300">
              Перевізник уже підписав. Після вашого підпису оплата резервується, а машина з’явиться на карті.
            </div>
          </div>
          <button
            type="button"
            onClick={() => updateTrip(trip.id, { status: "Завантаження", arrivalNote: "ETA" })}
            className="min-h-11 rounded-full bg-teal-400 px-6 font-semibold text-neutral-900 hover:bg-teal-300"
          >
            Підписати КЕП (імітація)
          </button>
        </div>
      )}

      <div className="mt-6 flex flex-wrap items-start gap-6">
        <section aria-labelledby="map-title" className="min-w-0 flex-[999_1_520px] rounded-2xl border border-neutral-200 bg-white p-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="map-title" className="text-xl font-bold">Авто на карті</h2>
            {open && trip.status === "В дорозі" && !atUnloading && (
              <p className="font-semibold" aria-live="polite">
                Залишилось {remainingKm} км · ≈ {Math.floor(remainingMin / 60)} год {remainingMin % 60} хв
              </p>
            )}
            {atUnloading && <p className="font-semibold text-teal-800">Авто прибуло до отримувача</p>}
            {trip.status === "Завантаження" && (
              <p className="font-semibold">
                {trip.driverStage === "at-loading" ? "Авто на завантаженні" : "Авто їде на завантаження"}
              </p>
            )}
            {trip.status === "Доставлено" && <p className="font-semibold text-teal-800">Доставлено</p>}
          </div>
          {delay > 0 && (
            <p className="mt-3 rounded-lg bg-amber-100 px-4 py-2 text-sm font-semibold text-amber-900">
              Водій повідомив про затримку: +{delay} хв. Час прибуття перераховано.
            </p>
          )}
          <div className="relative mt-4">
            <TripMap route={route} fromName={trip.from} toName={trip.to} truckIndex={open ? index : null} />
            {!open && (
              <div className="absolute inset-0 z-[500] flex items-center justify-center rounded-xl bg-white/80 p-6 text-center font-semibold">
                Трекінг відкриється після підписання договору-заявки
              </div>
            )}
          </div>
          <dl className="mt-4 flex flex-wrap gap-x-8 gap-y-2 text-sm">
            <div>
              <dt className="text-neutral-500">{trip.status === "Доставлено" ? "Прибув" : "Час прибуття"}</dt>
              <dd className="font-semibold">{trip.arrival} <span className="font-normal text-neutral-500">{trip.arrivalNote}</span></dd>
            </div>
            <div>
              <dt className="text-neutral-500">Перевізник</dt>
              <dd className="font-semibold">
                {carrier ? (
                  <Link href={`/carriers/${carrier.slug}`} className="text-teal-800 underline underline-offset-2 hover:text-teal-900">
                    {carrier.name}
                  </Link>
                ) : (
                  trip.carrier ?? "Ще не обрано"
                )}
              </dd>
            </div>
            <div>
              <dt className="text-neutral-500">Водій і авто</dt>
              <dd className="font-semibold">
                {open ? `Олег Мартинюк · ${carrier?.truck ?? "MAN TGX"} · AA 4512 KP` : "Після підписання договору"}
              </dd>
            </div>
          </dl>
        </section>

        <section aria-labelledby="steps-title" className="flex-[1_1_300px] rounded-2xl border border-neutral-200 bg-white p-5">
          <h2 id="steps-title" className="text-xl font-bold">Етапи рейсу</h2>
          <ol className="mt-4 flex flex-col">
            {steps.map((s, i) => (
              <li key={s.label} className="relative flex gap-3 pb-5 last:pb-0">
                {i < steps.length - 1 && (
                  <span aria-hidden="true" className={`absolute top-7 left-[11px] h-[calc(100%-24px)] w-0.5 ${s.state === "done" ? "bg-teal-600" : "bg-neutral-200"}`} />
                )}
                <span
                  aria-hidden="true"
                  className={`relative flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-bold ${
                    s.state === "done"
                      ? "bg-teal-700 text-white"
                      : s.state === "current"
                        ? "bg-teal-300 text-neutral-900 ring-4 ring-teal-100"
                        : "border border-neutral-300 bg-white text-neutral-500"
                  }`}
                >
                  {s.state === "done" ? "✓" : i + 1}
                </span>
                <div>
                  <div className={`text-sm ${s.state === "todo" ? "text-neutral-500" : "font-semibold text-neutral-900"}`}>{s.label}</div>
                  <div className="text-xs text-neutral-500">
                    {s.time ?? (s.state === "current" ? "зараз" : "")}
                    <span className="sr-only">{s.state === "done" ? " — виконано" : s.state === "current" ? " — поточний етап" : " — попереду"}</span>
                  </div>
                </div>
              </li>
            ))}
          </ol>
          {trip.events && trip.events.length > 0 && (
            <div className="mt-5 border-t border-neutral-200 pt-4">
              <h3 className="text-sm font-bold">Повідомлення від водія</h3>
              <ul aria-live="polite" className="mt-2 flex flex-col gap-2 text-sm">
                {trip.events.map((e, i) => (
                  <li key={i} className="flex gap-3">
                    <span className="w-11 shrink-0 font-semibold text-neutral-500">{e.time}</span>
                    <span className={e.kind === "warn" ? "font-semibold text-amber-900" : "text-neutral-800"}>{e.text}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      </div>

      <div className="mt-6 flex flex-wrap items-start gap-6">
        <section aria-labelledby="docs-title" className="min-w-0 flex-[2_1_420px] rounded-2xl border border-neutral-200 bg-white p-5">
          <h2 id="docs-title" className="text-xl font-bold">Документи</h2>
          <ul className="mt-3">
            {docs.map((d) => (
              <li key={d.name} className="flex flex-wrap items-center justify-between gap-3 border-t border-neutral-100 py-3 first:border-0">
                <span className="font-medium">{d.name}</span>
                <span className={`rounded-full px-3 py-1 text-xs font-semibold ${toneCls[d.tone]}`}>{d.status}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-neutral-500">Документи формуються з даних рейсу й підписуються КЕП через Вчасно ЕДО.</p>
        </section>

        <section aria-labelledby="pay-title" className="flex-[1_1_300px] rounded-2xl border border-neutral-200 bg-white p-5">
          <h2 id="pay-title" className="text-xl font-bold">Оплата</h2>
          <dl className="mt-3 flex flex-col gap-2 text-[15px]">
            <div className="flex justify-between gap-4"><dt>Фрахт</dt><dd className="font-semibold">{formatUah(trip.freightUah)}</dd></div>
            <div className="flex justify-between gap-4"><dt>Комісія платформи, 4%</dt><dd className="font-semibold">{formatUah(commission)}</dd></div>
          </dl>
          <p className={`mt-4 rounded-xl px-4 py-3 text-sm font-semibold ${rank < 2 ? toneCls.gray : rank < 4 ? toneCls.wait : toneCls.ok}`}>
            {rank < 2
              ? "Ще не зарезервовано"
              : rank < 4
                ? "Зарезервовано в банку-партнері. Перевізник отримає оплату після підтвердженого вивантаження."
                : "Виплачено перевізнику"}
          </p>
        </section>
      </div>
    </>
  );
}
