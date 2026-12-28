import { Suspense } from "react";
import InviteView from "@/views/InviteView";

// Запрошення перевіряється в браузері за посиланням із листа.
export const instant = false;

export default function Page() {
  return (
    <Suspense fallback={<main className="p-4 text-quiet">Завантаження…</main>}>
      <InviteView />
    </Suspense>
  );
}
