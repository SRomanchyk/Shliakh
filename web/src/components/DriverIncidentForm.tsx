"use client";

import { useRef, useState } from "react";

export type IncidentInput = { kind: string; note: string; photo: File | null };

const SITE_REASONS = ["Черга", "Відмова приймати", "Немає документів", "Розбіжність ваги"];

/** Д-4. «Проблема»: ДТП, поломка, проблема на завантаженні/вивантаженні, інше — з описом і фото. */
export default function DriverIncidentForm({
  status,
  busy,
  onSubmit,
}: {
  status: string;
  busy: boolean;
  onSubmit: (v: IncidentInput) => Promise<boolean>;
}) {
  const atUnloading = ["in_transit", "unloading"].includes(status);
  const kinds = [
    { code: "accident", label: "ДТП", urgent: true },
    { code: "breakdown", label: "Поломка", urgent: true },
    atUnloading
      ? { code: "unloading_issue", label: "Проблема на вивантаженні", urgent: false }
      : { code: "loading_issue", label: "Проблема на завантаженні", urgent: false },
    { code: "incident", label: "Інше", urgent: false },
  ];
  const [kind, setKind] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const photoInput = useRef<HTMLInputElement>(null);
  const site = kind === "loading_issue" || kind === "unloading_issue";
  const big = "flex h-14 w-full items-center justify-center rounded-lg text-[17px] font-semibold disabled:opacity-50";

  return (
    <form
      className="flex flex-col gap-2 rounded-lg border border-red-200 bg-white p-3"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!kind) return;
        if (await onSubmit({ kind, note: note.trim(), photo })) {
          setKind(null);
          setNote("");
          setPhoto(null);
        }
      }}
    >
      <div className="text-[13px] font-semibold text-red-800 uppercase">Що сталося?</div>
      <div className="grid grid-cols-2 gap-2">
        {kinds.map((k) => (
          <button
            type="button"
            key={k.code}
            onClick={() => setKind(k.code)}
            className={`min-h-12 rounded-lg border px-2 text-[15px] font-semibold leading-tight ${
              kind === k.code
                ? k.urgent ? "border-red-600 bg-red-600 text-white" : "border-red-400 bg-red-50 text-red-900"
                : "border-edge bg-white text-neutral-900"
            }`}
          >
            {k.label}
          </button>
        ))}
      </div>

      {kind === "accident" && (
        <a href="tel:112" className="flex h-12 items-center justify-center rounded-lg bg-red-700 text-[16px] font-semibold text-white hover:text-white">
          Є постраждалі — дзвоніть 112
        </a>
      )}

      {site && (
        <div className="flex flex-wrap gap-2">
          {SITE_REASONS.map((r) => (
            <button type="button" key={r} onClick={() => setNote((n) => (n ? `${n}, ${r.toLowerCase()}` : r))}
              className="h-10 rounded-full border border-edge bg-white px-3 text-[14px]">
              {r}
            </button>
          ))}
        </div>
      )}

      {kind && (
        <>
          <textarea
            className="min-h-20 rounded-lg border border-edge p-3 text-[16px]"
            placeholder={kind === "incident" ? "Опишіть, що сталося" : "Коротко: де, що, чи можете їхати далі"}
            required={kind === "incident" && !photo}
            maxLength={300}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <button type="button" className={`${big} border border-edge bg-white text-neutral-900`} onClick={() => photoInput.current?.click()}>
            {photo ? "Фото додано ✓ (замінити)" : "Додати фото"}
          </button>
          <input
            ref={photoInput}
            type="file"
            accept="image/*"
            capture="environment"
            className="hidden"
            onChange={(e) => {
              setPhoto(e.target.files?.[0] ?? null);
              e.target.value = "";
            }}
          />
          <button className={`${big} bg-red-700 text-white`} disabled={busy}>
            Повідомити
          </button>
        </>
      )}
    </form>
  );
}
