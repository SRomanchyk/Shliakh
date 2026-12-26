"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import Logo from "@/components/Logo";
import { Badge } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";

type DPoint = {
  name: string; address: string; lat: number; lng: number; hours: string; entrance_note: string;
  contact_name: string; contact_phone: string; queue_required: boolean;
};
type DTrip = {
  id: number; ttn_number: string; date: string; status: string; status_display: string; cargo: string;
  planned_t: number; loaded_t: number | null; unloaded_t: number | null; tractor: string; trailer: string | null;
  from: DPoint; to: DPoint; eta: string | null; distance_km: number | null; customer: string; consignee: string;
  signed_driver_at: string | null; ttn_fixed: boolean;
};
type Home = { driver: { name: string; carrier: string; carrier_phone: string }; trips: DTrip[]; recent: DTrip[] };

const MOVING = ["loading", "in_transit", "unloading"];
const GPS_EVERY_MS = 2 * 60 * 1000;

const navUrl = (p: DPoint) => `https://www.google.com/maps/dir/?api=1&destination=${p.lat},${p.lng}`;

function PlaceCard({ title, p }: { title: string; p: DPoint }) {
  return (
    <div className="rounded-lg border border-line bg-white p-3">
      <div className="text-[12px] font-semibold text-plum uppercase">{title}</div>
      <div className="mt-0.5 text-[16px] font-semibold">{p.name}</div>
      <div className="text-[14px]">{p.address}</div>
      {p.entrance_note && <div className="mt-1 text-[13px] text-neutral-700">{p.entrance_note}</div>}
      <div className="mt-1 text-[13px] text-quiet">
        Працює: {p.hours}
        {p.queue_required && " · потрібен запис у чергу"}
      </div>
      <div className="mt-2 grid grid-cols-2 gap-2">
        <a href={navUrl(p)} target="_blank" rel="noopener" className="flex h-11 items-center justify-center rounded-lg bg-teal text-[15px] font-semibold text-white hover:text-white">
          Навігація
        </a>
        <a href={`tel:${p.contact_phone}`} className="flex h-11 items-center justify-center rounded-lg border border-edge bg-white text-[15px] font-semibold text-neutral-900">
          Подзвонити
        </a>
      </div>
      <div className="mt-1 text-[12px] text-quiet">Контакт: {p.contact_name}</div>
    </div>
  );
}

/** Д-1…Д-4. Мобільна сторінка водія за особистим посиланням. */
export default function DriverView() {
  const { token } = useParams<{ token: string }>();
  const { data, error, reload } = useApi<Home>(`driver/${token}`);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [weight, setWeight] = useState("");
  const [ticket, setTicket] = useState("");
  const [delayOpen, setDelayOpen] = useState(false);
  const [delay, setDelay] = useState({ minutes: "30", reason: "" });
  const [gps, setGps] = useState<string>("");
  const [notice, setNotice] = useState<string | null>(null);
  const lastSent = useRef(0);
  const photoInput = useRef<HTMLInputElement>(null);

  const trip = data?.trips[0];

  const step = useCallback(
    async (name: string, body: object = {}) => {
      if (!trip) return false;
      setBusy(true);
      setProblem(null);
      try {
        await api(`driver/${token}/trips/${trip.id}/${name}`, { method: "POST", body });
        reload();
        return true;
      } catch (e) {
        setProblem(e instanceof ApiError ? e.message : "Немає зв’язку. Спробуйте ще раз.");
        return false;
      } finally {
        setBusy(false);
      }
    },
    [token, trip, reload],
  );

  // GPS з телефона, поки рейс у русі й сторінка відкрита (Д-2). Потрібен https або localhost.
  const tripId = trip?.id;
  const moving = trip ? MOVING.includes(trip.status) : false;
  useEffect(() => {
    if (!tripId || !moving) return;
    if (!("geolocation" in navigator)) return;
    const watch = navigator.geolocation.watchPosition(
      (pos) => {
        const now = Date.now();
        if (now - lastSent.current < GPS_EVERY_MS) return;
        lastSent.current = now;
        const speed = pos.coords.speed != null ? pos.coords.speed * 3.6 : null; // м/с → км/год
        api(`driver/${token}/trips/${tripId}/position`, {
          method: "POST",
          body: { lat: pos.coords.latitude, lng: pos.coords.longitude, speed_kmh: speed },
        })
          .then(() => setGps(`GPS надіслано о ${fmtDateTime(new Date().toISOString()).slice(-5)}`))
          .catch((e) => setGps(e instanceof ApiError ? `GPS: ${e.message}` : "GPS: немає зв’язку"));
      },
      (err) =>
        setGps(err.code === err.PERMISSION_DENIED ? "Дозвольте доступ до геолокації, щоб замовник бачив машину" : "GPS недоступний"),
      { enableHighAccuracy: true, maximumAge: 60_000, timeout: 30_000 },
    );
    return () => navigator.geolocation.clearWatch(watch);
  }, [tripId, moving, token]);

  async function sendPhoto(file: File) {
    if (!trip) return;
    setBusy(true);
    setProblem(null);
    try {
      const form = new FormData();
      form.append("photo", file);
      form.append("note", trip.status === "unloading" || trip.status === "delivered" ? "Талон на вивантаженні" : "Талон на завантаженні");
      const res = await fetch(`/api/driver/${token}/trips/${trip.id}/photo`, { method: "POST", body: form });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new ApiError(res.status, d.detail ?? "Не вдалося надіслати фото.");
      }
      setNotice("Фото надіслано");
      reload();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Немає зв’язку. Спробуйте ще раз.");
    } finally {
      setBusy(false);
    }
  }

  if (error) {
    return (
      <main className="mx-auto max-w-md p-4 text-[15px]">
        <Logo size={28} />
        <p className="mt-6 rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">
          {error.status === 404 ? "Посилання недійсне або відкликане. Попросіть диспетчера надіслати нове." : error.message}
        </p>
      </main>
    );
  }
  if (!data) return <main className="p-4 text-quiet">Завантаження…</main>;

  const big = "flex h-14 w-full items-center justify-center rounded-lg text-[17px] font-semibold disabled:opacity-50";
  const target = trip && ["in_transit", "unloading"].includes(trip.status) ? "to" : "from";

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col bg-page text-[15px]">
      <header className="flex items-center justify-between bg-plum px-4 py-2 text-white">
        <Logo light size={22} />
        <div className="text-right text-[13px] leading-tight">
          <div className="font-semibold">{data.driver.name}</div>
          <div className="text-white/75">{data.driver.carrier}</div>
        </div>
      </header>

      <div className="flex flex-col gap-3 p-3">
        {problem && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">{problem}</p>}
        {notice && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-emerald-900" onClick={() => setNotice(null)}>{notice}</p>}

        {!trip ? (
          <p className="rounded-lg border border-line bg-white p-4 text-center">Призначених рейсів немає. Диспетчер додасть рейс — він з’явиться тут.</p>
        ) : (
          <>
            <section className="rounded-lg border border-line bg-white p-3">
              <div className="flex items-center justify-between">
                <span className="text-[13px] text-quiet">ТТН {trip.ttn_number} · {fmtDate(trip.date)}</span>
                <Badge code={trip.status}>{trip.status_display}</Badge>
              </div>
              <div className="mt-1 text-[17px] font-semibold">{trip.cargo}</div>
              <div className="text-[14px] text-neutral-700">
                {trip.tractor}{trip.trailer && ` + ${trip.trailer}`} · план {fmtNum(trip.planned_t, 3)} т
                {trip.loaded_t != null && ` · завантажено ${fmtNum(trip.loaded_t, 3)} т`}
              </div>
              {trip.eta && trip.status === "in_transit" && (
                <div className="mt-1 text-[14px]">Прибуття ≈ <b>{fmtDateTime(trip.eta)}</b>{trip.distance_km && ` · маршрут ${trip.distance_km} км`}</div>
              )}
            </section>

            <PlaceCard title={target === "from" ? "Завантаження" : "Вивантаження"} p={trip[target]} />

            <section className="flex flex-col gap-2">
              {trip.status === "planned" && (
                <button className={`${big} bg-plum text-white`} disabled={busy} onClick={() => step("arrive_loading")}>
                  Я на місці (завантаження)
                </button>
              )}
              {trip.status === "in_transit" && (
                <button className={`${big} bg-plum text-white`} disabled={busy} onClick={() => step("arrive_unloading")}>
                  Я на місці (вивантаження)
                </button>
              )}
              {(trip.status === "loading" || trip.status === "unloading") && (
                <form
                  className="flex flex-col gap-2 rounded-lg border border-line bg-white p-3"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const ok = await step(trip.status === "loading" ? "load" : "deliver", { weight, ticket });
                    if (ok) {
                      setWeight("");
                      setTicket("");
                    }
                  }}
                >
                  <div className="text-[13px] font-semibold text-plum uppercase">Талон зважування</div>
                  <label className="flex flex-col gap-1">
                    <span className="text-[13px]">Вага нетто, т</span>
                    <input className="h-12 rounded-lg border border-edge px-3 text-[18px]" inputMode="decimal" placeholder="24,78" required value={weight} onChange={(e) => setWeight(e.target.value)} />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[13px]">Номер талону</span>
                    <input className="h-12 rounded-lg border border-edge px-3 text-[16px]" value={ticket} onChange={(e) => setTicket(e.target.value)} />
                  </label>
                  <button className={`${big} bg-plum text-white`} disabled={busy}>
                    {trip.status === "loading" ? "Завантажено, виїжджаю" : "Вивантажено"}
                  </button>
                </form>
              )}

              {["in_transit", "unloading"].includes(trip.status) && !trip.signed_driver_at && (
                <button className={`${big} border border-plum bg-white text-plum`} disabled={busy}
                  onClick={async () => (await step("sign")) && setNotice("Е-ТТН підписано")}>
                  Підписати е-ТТН
                </button>
              )}
              <div className="grid grid-cols-2 gap-2">
                <button className={`${big} border border-edge bg-white text-neutral-900`} disabled={busy} onClick={() => photoInput.current?.click()}>
                  Фото талону
                </button>
                <button className={`${big} border border-amber-300 bg-amber-50 text-amber-900`} disabled={busy} onClick={() => setDelayOpen((v) => !v)}>
                  Затримка
                </button>
              </div>
              <input
                ref={photoInput}
                type="file"
                accept="image/*"
                capture="environment"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) sendPhoto(file);
                  e.target.value = "";
                }}
              />

              {delayOpen && (
                <form
                  className="flex flex-col gap-2 rounded-lg border border-amber-200 bg-white p-3"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (await step("delay", delay)) {
                      setDelayOpen(false);
                      setNotice(`Затримку на ${delay.minutes} хв записано в журнал рейсу: її бачать замовник і одержувач`);
                    }
                  }}
                >
                  <div className="grid grid-cols-4 gap-2">
                    {["15", "30", "60", "120"].map((m) => (
                      <button type="button" key={m} onClick={() => setDelay((d) => ({ ...d, minutes: m }))}
                        className={`h-11 rounded-lg border text-[15px] font-semibold ${delay.minutes === m ? "border-amber-500 bg-amber-100" : "border-edge bg-white"}`}>
                        {m} хв
                      </button>
                    ))}
                  </div>
                  <input className="h-11 rounded-lg border border-edge px-3" placeholder="Причина: черга, ремонт, погода…" value={delay.reason}
                    onChange={(e) => setDelay((d) => ({ ...d, reason: e.target.value }))} />
                  <button className={`${big} bg-amber-600 text-white`} disabled={busy}>Повідомити про затримку</button>
                </form>
              )}

              {moving && <p className="text-center text-[12px] text-quiet">{gps || "Геолокація вмикається…"}</p>}
              {data.driver.carrier_phone && (
                <a href={`tel:${data.driver.carrier_phone}`} className="text-center text-[14px]">Подзвонити диспетчеру</a>
              )}
            </section>

            {data.trips.length > 1 && (
              <section>
                <h2 className="mb-1 px-1 text-[13px] font-semibold text-plum uppercase">Наступні рейси</h2>
                <ul className="flex flex-col gap-2">
                  {data.trips.slice(1).map((t) => (
                    <li key={t.id} className="rounded-lg border border-line bg-white p-3 text-[14px]">
                      <div className="flex justify-between"><b>{fmtDate(t.date)}</b><span className="text-quiet">ТТН {t.ttn_number}</span></div>
                      {t.from.name} → {t.to.name}
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}

        {data.recent.length > 0 && (
          <section>
            <h2 className="mb-1 px-1 text-[13px] font-semibold text-quiet uppercase">Виконані</h2>
            <ul className="flex flex-col gap-1 text-[13px] text-quiet">
              {data.recent.map((t) => (
                <li key={t.id} className="px-1">{fmtDate(t.date, false)} · {t.ttn_number} · {t.from.name} → {t.to.name} · {fmtNum(t.unloaded_t, 3)} т</li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </main>
  );
}
