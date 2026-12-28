import { Suspense } from "react";
import VerifyEmailView from "@/views/VerifyEmailView";

// Посилання з листа перевіряється в браузері.
export const instant = false;

export default function Page() {
  return (
    <Suspense fallback={<main className="p-4 text-quiet">Завантаження…</main>}>
      <VerifyEmailView />
    </Suspense>
  );
}
