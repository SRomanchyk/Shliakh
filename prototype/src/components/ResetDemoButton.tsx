"use client";

import { resetDemo } from "@/lib/demoStore";

export default function ResetDemoButton() {
  return (
    <button
      type="button"
      onClick={() => {
        if (window.confirm("Прибрати рейси, створені під час показу, і повернути початкові демо-дані?")) resetDemo();
      }}
      className="min-h-9 rounded-lg px-2 text-left text-xs font-semibold text-teal-300 underline-offset-2 hover:underline"
    >
      Скинути демо
    </button>
  );
}
