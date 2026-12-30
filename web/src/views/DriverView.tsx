"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import Logo from "@/components/Logo";
import DriverIncidentForm, { type IncidentInput } from "@/components/DriverIncidentForm";
import DriverNotices from "@/components/DriverNotices";
import DriverQueueCard, { arrivalCoords, useQueuePolling, type DriverQueue } from "@/components/DriverQueueCard"; // черга (хвиля 2)
import { Badge } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { forgetHome, loadHome, saveHome, useDriverQueue, type QueuedAction } from "@/lib/driverOffline";
import { forgetDriverToken, saveDriverToken } from "@/lib/driverSession";
import { fmtDate, fmtDateTime, fmtNum } from "@/lib/format";

type DPoint = {
  name: string; address: string; lat: number; lng: number; hours: string; entrance_note: string;
  contact_name: string; contact_phone: string; queue_required: boolean;
  /** Примітка до точки саме в цьому замовленні (Д-1); у старих збережених даних її може не бути. */
  order_note?: string;
};
type DTrip = {
  id: number; ttn_number: string; date: string; status: string; status_display: string; cargo: string;
  planned_t: number; loaded_t: number | null; unloaded_t: number | null; tractor: string; trailer: string | null;
  from: DPoint; to: DPoint; eta: string | null; incident_since?: string | null; distance_km: number | null; customer: string; consignee: string;
  signed_driver_at: string | null; ttn_fixed: boolean;
  /** Години вікна завантаження замовлення (хвиля 4): «з 08:00 до 14:00» або порожньо. */
  loading_hours?: string;
  /** Заміни екіпажу в рейсі (запити на зміну): лише нові значення */
  crew_changes?: { at: string; text: string; reason: string }[];
  /** Черга (хвиля 2): слот, № у черзі, виклик «заїжджайте» */
  queue?: DriverQueue | null;
  /** Переадресація й переїзд: нова точка (лише нові значення, без сум) */
  route_changes?: { at: string; kind: string; kind_display: string; stage: string; text: string; reason: string }[];
};
type Home = {
  driver: { name: string; carrier: string; carrier_phone: string };
  dispatcher: { name: string; phone: string } | null;
  trips: DTrip[];
  recent: DTrip[];
};

const MOVING = ["loading", "in_transit", "unloading"];
const GPS_EVERY_MS = 2 * 60 * 1000;
const STATUS_LABEL: Record<string, string> = {
  planned: "Заплановано", loading: "Завантаження", in_transit: "В дорозі", unloading: "Розвантаження", delivered: "Доставлено",
};
const INCIDENT_LABEL: Record<string, string> = {
  accident: "ДТП", breakdown: "Поломка", loading_issue: "Проблема на завантаженні",
  unloading_issue: "Проблема на вивантаженні", incident: "Проблема",
};

const navUrl = (p: DPoint) => `https://www.google.com/maps/dir/?api=1&destination=${p.lat},${p.lng}`;
const hhmm = (iso: string) => fmtDateTime(iso).slice(-5);

function parseWeight(v: string): number | null {
  const n = Number(v.trim().replace(",", "."));
  return Number.isFinite(n) && n > 0 && n <= 100 ? n : null;
}

/** Що водій уже зробив на телефоні, але сервер ще не отримав: показуємо рейс «наперед». */
function withPending(t: DTrip, pending: QueuedAction[]): DTrip {
  let r = t;
  for (const a of pending) {
    if (a.tripId !== t.id) continue;
    const w = typeof a.body.weight === "string" ? parseWeight(a.body.weight) : null;
    if (a.step === "arrive_loading" && r.status === "planned") r = { ...r, status: "loading" };
    else if (a.step === "load" && r.status === "loading") r = { ...r, status: "in_transit", loaded_t: w };
    else if (a.step === "arrive_unloading" && r.status === "in_transit") r = { ...r, status: "unloading" };
    else if (a.step === "deliver" && r.status === "unloading") r = { ...r, status: "delivered", unloaded_t: w };
  }
  return r === t ? t : { ...r, status_display: `${STATUS_LABEL[r.status]} · не надіслано` };
}

/** Дані сторінки: з сервера, а без мережі — останні збережені на телефоні. */
function useDriverHome(token: string) {
  const [tick, setTick] = useState(0);
  const [state, setState] = useState<{ data: Home | null; error: ApiError | null; savedAt: string | null }>({
    data: null, error: null, savedAt: null,
  });
  useEffect(() => {
    let alive = true;
    api<Home>(`driver/${token}`)
      .then((data) => {
        saveHome(token, data);
        saveDriverToken(token); // наступного разу /driver відкриє рейси без коду
        if (alive) setState({ data, error: null, savedAt: null });
      })
      .catch((e) => {
        if (!alive) return;
        if (e instanceof ApiError && e.status === 404) {
          forgetHome(token);
          forgetDriverToken(token);
          setState({ data: null, error: e, savedAt: null });
          return;
        }
        const cached = loadHome<Home>(token);
        setState((s) => {
          if (s.data) return { ...s, savedAt: s.savedAt ?? new Date().toISOString() };
          if (cached) return { data: cached.data, error: null, savedAt: cached.savedAt };
          return { data: null, error: e instanceof ApiError ? e : new ApiError(0, "Немає зв’язку із сервером."), savedAt: null };
        });
      });
    return () => {
      alive = false;
    };
  }, [token, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  // Зв'язок повернувся — оновити дані з сервера
  useEffect(() => {
    window.addEventListener("online", reload);
    return () => window.removeEventListener("online", reload);
  }, [reload]);
  return { ...state, reload };
}

function PlaceCard({ title, p }: { title: string; p: DPoint }) {
  return (
    <div className="rounded-lg border border-line bg-white p-3">
      <div className="text-[12px] font-semibold text-plum uppercase">{title}</div>
      <div className="mt-0.5 text-[16px] font-semibold">{p.name}</div>
      <div className="text-[14px]">{p.address}</div>
      {p.entrance_note && <div className="mt-1 text-[13px] text-neutral-700">{p.entrance_note}</div>}
      {p.order_note && <div className="mt-1 text-[13px] font-semibold text-neutral-800">У цьому рейсі: {p.order_note}</div>}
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

/** Д-1…Д-4. Мобільна сторінка водія за особистим посиланням. Працює й без мережі (див. lib/driverOffline). */
/** Показуємо, доки в черзі є ненадіслані дії; коли все дійшло — ховаємо. */
const QUEUED_NOTICE = "Немає зв’язку. Збережено на телефоні — надішлемо, щойно з’явиться мережа.";

export default function DriverView() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const { data, error, savedAt, reload } = useDriverHome(token);
  const queue = useDriverQueue(token, reload);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [weight, setWeight] = useState("");
  const [ticket, setTicket] = useState("");
  const [panel, setPanel] = useState<"delay" | "incident" | null>(null);
  const [delay, setDelay] = useState({ minutes: "30", reason: "", air_alert: false });
  const [gps, setGps] = useState<string>("");
  const [notice, setNotice] = useState<string | null>(null);
  const lastSent = useRef(0);
  const photoInput = useRef<HTMLInputElement>(null);

  const serverTrip = data?.trips[0];
  const trip = serverTrip ? withPending(serverTrip, queue.pending) : undefined;
  const waiting = queue.pending.filter((a) => a.step !== "position");
  const waitingGps = queue.pending.length - waiting.length;
  const tripWaiting = trip ? waiting.some((a) => a.tripId === trip.id) : false;
  useQueuePolling(serverTrip?.queue, reload); // черга: у черзі — оновлюємо сторінку, щоб виклик з'явився сам

  /** Дія водія: у чергу на телефоні й одразу на сервер, якщо є мережа.
   *  Повертає "sent" (дійшло), "queued" (збережено, надішлемо пізніше) або false (сервер не прийняв). */
  const act = useCallback(
    async (step: string, body: Record<string, string | number | null>, label: string, photo?: File | null) => {
      if (!trip) return false as const;
      setBusy(true);
      setProblem(null);
      try {
        const r = await queue.enqueue({ tripId: trip.id, step, body, label, photo: photo ?? undefined, photoName: photo?.name });
        if (r.state === "rejected") {
          setProblem(r.message);
          return false as const;
        }
        if (r.state === "queued") setNotice(QUEUED_NOTICE);
        else setNotice(null);
        return r.state;
      } finally {
        setBusy(false);
      }
    },
    [trip, queue],
  );

  // GPS з телефона, поки рейс у русі й сторінка відкрита (Д-2). Потрібен https або localhost.
  const tripId = trip?.id;
  const moving = trip ? MOVING.includes(trip.status) : false;
  const enqueue = queue.enqueue;
  useEffect(() => {
    if (!tripId || !moving) return;
    if (!("geolocation" in navigator)) return;
    const watch = navigator.geolocation.watchPosition(
      (pos) => {
        const now = Date.now();
        if (now - lastSent.current < GPS_EVERY_MS) return;
        lastSent.current = now;
        const speed = pos.coords.speed != null ? pos.coords.speed * 3.6 : null; // м/с → км/год
        const at = new Date(pos.timestamp || now).toISOString();
        enqueue({
          tripId, step: "position", label: "GPS", at,
          body: { lat: pos.coords.latitude, lng: pos.coords.longitude, speed_kmh: speed },
        }).then((r) =>
          setGps(r.state === "sent" ? `GPS надіслано о ${hhmm(at)}` : r.state === "queued" ? `GPS збережено о ${hhmm(at)}, надішлемо пізніше` : `GPS: ${r.message}`),
        );
      },
      (err) =>
        setGps(err.code === err.PERMISSION_DENIED ? "Дозвольте доступ до геолокації, щоб замовник бачив машину" : "GPS недоступний"),
      { enableHighAccuracy: true, maximumAge: 60_000, timeout: 30_000 },
    );
    return () => navigator.geolocation.clearWatch(watch);
  }, [tripId, moving, enqueue]);

  async function sign() {
    if (!trip) return;
    setBusy(true);
    setProblem(null);
    try {
      await api(`driver/${token}/trips/${trip.id}/sign`, { method: "POST", body: {} });
      setNotice("Е-ТТН підписано");
      reload();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Для підпису потрібен зв’язок. Спробуйте, коли з’явиться мережа.");
    } finally {
      setBusy(false);
    }
  }

  /** «Вийти»: посилання на цьому телефоні перестає діяти на сервері й забувається тут. */
  async function logout() {
    const question = waiting.length
      ? `Є ненадіслані дії (${waiting.length}) — після виходу вони пропадуть. Все одно вийти?`
      : "Вийти? Увійти знову можна за номером телефону й кодом з SMS.";
    if (!window.confirm(question)) return;
    setBusy(true);
    setProblem(null);
    try {
      await api(`driver/${token}/logout`, { method: "POST", body: {} });
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) {
        setProblem(e instanceof ApiError ? e.message : "Щоб вийти, потрібен зв’язок. Спробуйте, коли з’явиться мережа.");
        setBusy(false);
        return;
      }
    }
    forgetHome(token);
    forgetDriverToken(token);
    router.replace("/driver");
  }

  if (error) {
    return (
      <main className="mx-auto max-w-md p-4 text-[15px]">
        <Logo size={28} />
        <p className="mt-6 rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">
          {error.status === 404
            ? "Вхід більше не діє: ви вийшли, посилання відкликане або ви давно не заходили. Увійдіть за номером телефону або попросіть диспетчера нове посилання."
            : error.message}
        </p>
        {error.status === 404 ? (
          <Link href="/driver" className="mt-3 flex h-12 w-full items-center justify-center rounded-lg bg-plum font-semibold text-white hover:text-white">
            Увійти за номером телефону
          </Link>
        ) : (
          <button className="mt-3 h-12 w-full rounded-lg border border-edge bg-white font-semibold" onClick={reload}>Спробувати ще</button>
        )}
      </main>
    );
  }
  if (!data) return <main className="p-4 text-quiet">Завантаження…</main>;

  const big = "flex h-14 w-full items-center justify-center rounded-lg text-[17px] font-semibold disabled:opacity-50";
  const target = trip && ["in_transit", "unloading", "delivered"].includes(trip.status) ? "to" : "from";
  const dispatcher = data.dispatcher ?? null;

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
        {/* Сповіщення водію: банер, звук, push на телефон (рішення 29.12.2026) */}
        <DriverNotices token={token} onNew={reload} />
        {(!queue.online || savedAt || waiting.length > 0) && (
          <div role="status" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-amber-950">
            <div className="font-semibold">{queue.online && !savedAt ? "Надсилаємо…" : "Немає зв’язку"}</div>
            {savedAt && <div className="text-[13px]">Показано дані, збережені о {hhmm(savedAt)}.</div>}
            {waiting.length > 0 && (
              <>
                <div className="text-[14px]">
                  Чекають надсилання: <b>{waiting.length}</b>
                  {waitingGps > 0 && ` (і ${waitingGps} GPS-точок)`}. Збережено на телефоні — не загубляться.
                </div>
                <ul className="mt-1 text-[13px]">
                  {waiting.map((a) => <li key={a.id}>{hhmm(a.at)} · {a.label}</li>)}
                </ul>
                <button className="mt-2 h-11 w-full rounded-lg border border-amber-400 bg-white font-semibold" onClick={() => queue.flush()}>
                  Надіслати зараз
                </button>
              </>
            )}
          </div>
        )}
        {queue.rejected.length > 0 && (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">
            <div className="font-semibold">Сервер не прийняв:</div>
            <ul className="text-[14px]">
              {queue.rejected.map((r) => <li key={r.id}>{hhmm(r.at)} · {r.label}: {r.message}</li>)}
            </ul>
            <div className="text-[13px]">Подзвоніть диспетчеру, якщо це важливо.</div>
            <button className="mt-2 h-10 w-full rounded-lg border border-red-300 bg-white font-semibold" onClick={queue.dismissRejected}>Зрозуміло</button>
          </div>
        )}
        {problem && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">{problem}</p>}
        {notice && !(notice === QUEUED_NOTICE && waiting.length === 0) && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-emerald-900" onClick={() => setNotice(null)}>{notice}</p>}

        {!trip ? (
          <p className="rounded-lg border border-line bg-white p-4 text-center">Призначених рейсів немає. Диспетчер додасть рейс — він з’явиться тут.</p>
        ) : (
          <>
            <section className="rounded-lg border border-line bg-white p-3">
              <div className="flex items-center justify-between">
                <span className="text-[13px] text-quiet">ТТН {trip.ttn_number} · {fmtDate(trip.date)}{trip.loading_hours && `, ${trip.loading_hours}`}</span>
                <Badge code={trip.status}>{trip.status_display}</Badge>
              </div>
              <div className="mt-1 text-[17px] font-semibold">{trip.cargo}</div>
              <div className="text-[14px] text-neutral-700">
                {trip.tractor}{trip.trailer && ` + ${trip.trailer}`} · план {fmtNum(trip.planned_t, 3)} т
                {trip.loaded_t != null && ` · завантажено ${fmtNum(trip.loaded_t, 3)} т`}
              </div>
              {trip.incident_since && (
                <div className="mt-1 text-[14px] font-semibold text-red-700">Інцидент з {fmtDateTime(trip.incident_since)}: диспетчер вирішує, що далі</div>
              )}
              {(trip.crew_changes ?? []).map((c) => (
                <div key={c.at} className="mt-2 rounded border border-amber-200 bg-amber-50 p-2 text-[13px] text-amber-900">
                  <b>Екіпаж змінено {fmtDateTime(c.at)}.</b> Тепер: {c.text}. Причина: {c.reason}
                </div>
              ))}
              {(trip.route_changes ?? []).map((c) => (
                <div key={`route-${c.at}`} className="mt-2 rounded border-2 border-red-300 bg-red-50 p-2 text-[14px] text-red-900">
                  <b>Маршрут змінено {fmtDateTime(c.at)} ({c.kind_display.toLowerCase()}).</b> {c.text}. Причина: {c.reason}.
                  {" "}Їдьте за новою адресою нижче.
                </div>
              ))}
              {trip.eta && trip.status === "in_transit" && (
                <div className="mt-1 text-[14px]">Прибуття ≈ <b>{fmtDateTime(trip.eta)}</b>{trip.distance_km && ` · маршрут ${trip.distance_km} км`}</div>
              )}
            </section>

            <PlaceCard title={target === "from" ? "Завантаження" : "Вивантаження"} p={trip[target]} />
            <DriverQueueCard q={trip.queue} busy={busy} onEnter={() => act("queue_enter", {}, "Заїжджаю")} />

            <section className="flex flex-col gap-2">
              {trip.status === "planned" && (
                <button className={`${big} bg-plum text-white`} disabled={busy} onClick={async () => act("arrive_loading", await arrivalCoords(), "Я на місці (завантаження)")}>
                  Я на місці (завантаження)
                </button>
              )}
              {trip.status === "in_transit" && (
                <button className={`${big} bg-plum text-white`} disabled={busy} onClick={async () => act("arrive_unloading", await arrivalCoords(), "Я на місці (вивантаження)")}>
                  Я на місці (вивантаження)
                </button>
              )}
              {(trip.status === "loading" || trip.status === "unloading") && (
                <form
                  className="flex flex-col gap-2 rounded-lg border border-line bg-white p-3"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (parseWeight(weight) == null) {
                      setProblem("Вкажіть вагу числом від 0 до 100 т, напр. 24,78.");
                      return;
                    }
                    const loading = trip.status === "loading";
                    const label = `${loading ? "Завантажено" : "Вивантажено"} ${weight.trim()} т`;
                    if (await act(loading ? "load" : "deliver", { weight: weight.trim(), ticket: ticket.trim() }, label)) {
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
              {trip.status === "delivered" && (
                <p className="rounded-lg border border-line bg-white p-3 text-center">Вивантаження записано. Надішлемо, щойно з’явиться зв’язок.</p>
              )}

              {["in_transit", "unloading"].includes(trip.status) && !trip.signed_driver_at && !tripWaiting && (
                <button className={`${big} border border-plum bg-white text-plum`} disabled={busy || !queue.online} onClick={sign}>
                  {queue.online ? "Підписати е-ТТН" : "Підпис е-ТТН — коли буде зв’язок"}
                </button>
              )}

              {trip.status !== "delivered" && (
                <>
                  <div className="grid grid-cols-2 gap-2">
                    <button className={`${big} border border-edge bg-white text-neutral-900`} disabled={busy} onClick={() => photoInput.current?.click()}>
                      Фото талону
                    </button>
                    <button className={`${big} border border-amber-300 bg-amber-50 text-amber-900`} disabled={busy}
                      onClick={() => setPanel((p) => (p === "delay" ? null : "delay"))}>
                      Затримка
                    </button>
                  </div>
                  <button className={`${big} border border-red-300 bg-red-50 text-red-800`} disabled={busy}
                    onClick={() => setPanel((p) => (p === "incident" ? null : "incident"))}>
                    Проблема: ДТП, поломка, черга…
                  </button>
                </>
              )}
              <input
                ref={photoInput}
                type="file"
                accept="image/*"
                capture="environment"
                className="hidden"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (!file) return;
                  const note = ["unloading", "in_transit"].includes(trip.status) ? "Талон на вивантаженні" : "Талон на завантаженні";
                  if ((await act("photo", { note }, "Фото талону", file)) === "sent") setNotice("Фото надіслано");
                }}
              />

              {panel === "delay" && (
                <form
                  className="flex flex-col gap-2 rounded-lg border border-amber-200 bg-white p-3"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const r = await act("delay", { minutes: Number(delay.minutes), reason: delay.reason || (delay.air_alert ? "Повітряна тривога" : ""), air_alert: delay.air_alert ? 1 : null }, `Затримка ${delay.minutes} хв`);
                    if (r) setPanel(null);
                    if (r === "sent") setNotice(`Затримку на ${delay.minutes} хв записано в журнал рейсу: її бачать замовник і одержувач`);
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
                  <label className="flex min-h-11 items-center gap-2 text-[15px]">
                    <input type="checkbox" className="h-5 w-5" checked={delay.air_alert}
                      onChange={(e) => setDelay((d) => ({ ...d, air_alert: e.target.checked }))} />
                    Повітряна тривога
                  </label>
                  <button className={`${big} bg-amber-600 text-white`} disabled={busy}>Повідомити про затримку</button>
                </form>
              )}

              {panel === "incident" && (
                <DriverIncidentForm
                  status={trip.status}
                  busy={busy}
                  onSubmit={async (v: IncidentInput) => {
                    const r = await act("incident", { kind: v.kind, note: v.note }, INCIDENT_LABEL[v.kind] ?? "Проблема", v.photo);
                    if (r) setPanel(null);
                    if (r === "sent") setNotice("Записано в журнал рейсу. Диспетчер, замовник і одержувач це бачать.");
                    return Boolean(r);
                  }}
                />
              )}

              {moving && <p className="text-center text-[12px] text-quiet">{gps || "Геолокація вмикається…"}</p>}
            </section>
          </>
        )}

        {dispatcher && (
          <a href={`tel:${dispatcher.phone}`} className={`${big} flex-col border border-plum bg-white leading-tight text-plum`}>
            <span>Подзвонити диспетчеру</span>
            <span className="text-[12px] font-normal">{dispatcher.name}</span>
          </a>
        )}

        {data.trips.length > 1 && (
          <section>
            <h2 className="mb-1 px-1 text-[13px] font-semibold text-plum uppercase">Наступні рейси</h2>
            <ul className="flex flex-col gap-2">
              {data.trips.slice(1).map((t) => (
                <li key={t.id} className="rounded-lg border border-line bg-white p-3 text-[14px]">
                  <div className="flex justify-between"><b>{fmtDate(t.date)}{t.loading_hours && `, ${t.loading_hours}`}</b><span className="text-quiet">ТТН {t.ttn_number}</span></div>
                  {t.from.name} → {t.to.name}
                </li>
              ))}
            </ul>
          </section>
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

        <button className="mt-2 h-11 w-full rounded-lg border border-edge bg-white text-[15px] text-neutral-700 disabled:opacity-50"
          disabled={busy} onClick={logout}>
          Вийти
        </button>
      </div>
    </main>
  );
}
