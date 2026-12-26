"use client";

import Link from "next/link";

/** Аркуш А4 для друку або збереження в PDF («Друк» → «Зберегти як PDF»). */
export default function DocSheet({ back, children }: { back: { href: string; label: string }; children: React.ReactNode }) {
  return (
    <div className="bg-page pb-8 print:bg-white print:pb-0">
      <div className="control-panel print:hidden">
        <Link href={back.href}>← {back.label}</Link>
        <span className="text-[12px] text-quiet">Щоб отримати PDF: «Друк» → принтер «Зберегти як PDF».</span>
        <button className="btn ml-auto" onClick={() => window.print()}>Друк / PDF</button>
      </div>
      <article className="doc mx-auto mt-4 max-w-[210mm] bg-white px-12 py-10 text-[12px] leading-snug text-black shadow print:mt-0 print:max-w-none print:p-0 print:shadow-none">
        {children}
      </article>
    </div>
  );
}

export function DocTable({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <table className="w-full border-collapse">
      <tbody>
        {rows.map(([k, v]) => (
          <tr key={k}>
            <th className="w-[38%] border border-neutral-400 bg-neutral-50 px-2 py-1 text-left align-top font-semibold">{k}</th>
            <td className="border border-neutral-400 px-2 py-1 align-top">{v || "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Signatures({ parties }: { parties: { role: string; name: string; signedAt: string | boolean | null }[] }) {
  return (
    <div className="mt-8 grid grid-cols-2 gap-x-10 gap-y-6">
      {parties.map((p) => (
        <div key={p.role}>
          <div className="font-semibold">{p.role}</div>
          <div>{p.name}</div>
          <div className="mt-6 border-b border-black" />
          <div className="mt-0.5 text-[10px] text-neutral-600">
            {typeof p.signedAt === "string"
              ? `Підписано на платформі ${new Date(p.signedAt).toLocaleString("uk-UA")} (імітація КЕП)`
              : p.signedAt ? "Підписано на платформі (імітація КЕП)" : "підпис / КЕП"}
          </div>
        </div>
      ))}
    </div>
  );
}
