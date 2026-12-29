"use client";

import { useState } from "react";
import { Dialog, Problem, Row, ScanInput, useForm } from "@/components/FormKit";
import { Empty, Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import { TITLE_DOC } from "@/lib/choices";
import { fmtDateTime } from "@/lib/format";
import type { Point, PointCorrection } from "@/lib/types";

/** «Запропонувати виправлення»: змінює точку лише власник або оператор, інші пишуть, що не так. */
export function SuggestDialog({ point, onClose, onDone }: { point: Point; onClose: () => void; onDone: () => void }) {
  const f = useForm({ text: "" });
  return (
    <Dialog title={`Виправлення: ${point.name}`} onClose={onClose}
      footer={
        <>
          <button className="btn" disabled={f.busy} onClick={async () => (await f.submit(`points/${point.id}/suggest`)) && onDone()}>
            {f.busy ? "Надсилаю…" : "Надіслати"}
          </button>
          <button className="btn-secondary" onClick={onClose}>Скасувати</button>
        </>
      }>
      <Problem text={f.problem} />
      <p className="mb-2 text-[13px] text-quiet">
        Пропозицію побачать {point.owner_name ? `власник складу (${point.owner_name})` : "оператор платформи (власник ще не вказаний)"} і оператор.
      </p>
      <Row label="Що виправити" error={f.err("text")} hint="Напр. «в’їзд перенесли на вул. Шкільну», «мітка стоїть на сусідньому складі», «інший телефон»">
        <textarea className="field min-h-24" maxLength={1000} value={f.values.text} onChange={(e) => f.set("text", e.target.value)} />
      </Row>
    </Dialog>
  );
}

/** «Це мій склад»: заявка оператору з документом права власності чи оренди. */
export function ClaimDialog({ point, onClose, onDone }: { point: Point; onClose: () => void; onDone: () => void }) {
  const f = useForm({ title_doc_kind: "", note: "" });
  return (
    <Dialog title={`Це мій склад: ${point.name}`} onClose={onClose}
      footer={
        <>
          <button className="btn" disabled={f.busy} onClick={async () => (await f.submit(`points/${point.id}/claim`)) && onDone()}>
            {f.busy ? "Надсилаю…" : "Подати заявку"}
          </button>
          <button className="btn-secondary" onClick={onClose}>Скасувати</button>
        </>
      }>
      <Problem text={f.problem} />
      <p className="mb-2 text-[13px] text-quiet">
        Оператор звірить адресу з документом і запише вашу компанію власником. Після цього точку змінюєте ви, а інші компанії пропонують виправлення.
        {point.owner_name && ` Зараз власником записано: ${point.owner_name}.`}
      </p>
      <Row label="Документ" error={f.err("title_doc_kind")}>
        <select className="field" value={f.values.title_doc_kind} onChange={(e) => f.set("title_doc_kind", e.target.value)}>
          <option value="">— оберіть —</option>
          {TITLE_DOC.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      </Row>
      <Row label="Скан документа" error={f.err("title_doc_scan")}>
        <ScanInput has={false} onChange={(file) => f.setFile("title_doc_scan", file)} />
      </Row>
      <Row label="Коментар" error={f.err("note")}>
        <input className="field" maxLength={500} value={f.values.note} onChange={(e) => f.set("note", e.target.value)} />
      </Row>
    </Dialog>
  );
}

/** Пропозиції виправлення точки: власник розглядає, інші бачать свої. */
export function CorrectionsDialog({ point, onClose, onChanged }: { point: Point; onClose: () => void; onChanged: () => void }) {
  const { data, error, loading, reload } = useApi<PointCorrection[]>(`points/${point.id}/corrections`);
  const [reply, setReply] = useState<Record<number, string>>({});
  const f = useForm({});

  async function resolve(c: PointCorrection, status: "accepted" | "rejected") {
    if (await f.submit(`points/corrections/${c.id}/resolve`, { status, reply: reply[c.id] ?? "" })) {
      reload();
      onChanged();
    }
  }

  return (
    <Dialog title={`Пропозиції виправлення: ${point.name}`} onClose={onClose}
      footer={<button className="btn-secondary" onClick={onClose}>Закрити</button>}>
      <Problem text={f.problem} />
      <Loading error={error} loading={loading && !data} />
      {data && data.length === 0 && <Empty>Пропозицій немає.</Empty>}
      <ul className="flex flex-col gap-2">
        {data?.map((c) => (
          <li key={c.id} className="rounded border border-line p-2">
            <div className="text-[12px] text-quiet">{fmtDateTime(c.created_at)} · {c.company_name} · {c.status_display}</div>
            <div className="my-1">{c.text}</div>
            {c.reply && <div className="text-[12px]">Відповідь: {c.reply}</div>}
            {c.status === "open" && point.can_edit && (
              <div className="mt-1 flex flex-wrap items-center gap-2">
                <input className="field min-w-0 flex-1" placeholder="Відповідь (необов’язково)" maxLength={500}
                  value={reply[c.id] ?? ""} onChange={(e) => setReply((s) => ({ ...s, [c.id]: e.target.value }))} />
                <button className="btn-secondary" disabled={f.busy} onClick={() => resolve(c, "accepted")}>Враховано</button>
                <button className="btn-secondary" disabled={f.busy} onClick={() => resolve(c, "rejected")}>Відхилити</button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </Dialog>
  );
}
