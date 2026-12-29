import type { PointBrief } from "@/lib/types";

/** Посилання «Відкрити в Google Maps» — без ключів і без вбудованої карти Google (рішення 28.12.2026). */
export function mapsUrl(lat: number | string, lng: number | string) {
  return `https://www.google.com/maps/search/?api=1&query=${lat},${lng}`;
}

export function MapsLink({ lat, lng, className = "" }: { lat: number | string; lng: number | string; className?: string }) {
  return (
    <a href={mapsUrl(lat, lng)} target="_blank" rel="noreferrer" className={`whitespace-nowrap text-[12px] ${className}`}>
      Відкрити в Google Maps ↗
    </a>
  );
}

/** Позначка перевірки точки оператором: перевізники бачать, що адресу ще не підтверджено. */
export function VerifiedBadge({ verified }: { verified: boolean }) {
  return verified ? (
    <span className="badge bg-green-100 text-green-800" title="Оператор перевірив адресу за документом, мітку й контакт">перевірено</span>
  ) : (
    <span className="badge bg-amber-100 text-amber-900" title="Оператор ще не перевірив адресу й мітку на карті">не перевірено</span>
  );
}

/** Точка в замовленні: назва, адреса, години, позначка перевірки, примітка до цього замовлення. */
export function PointLine({ p, note }: { p: PointBrief; note?: string }) {
  return (
    <>
      {p.name} {!p.verified && <VerifiedBadge verified={false} />}
      <div className="text-[12px] text-quiet">{p.address}{p.hours && ` · ${p.hours}`}</div>
      {note && <div className="text-[12px]">Примітка: {note}</div>}
      <MapsLink lat={p.lat} lng={p.lng} />
    </>
  );
}
