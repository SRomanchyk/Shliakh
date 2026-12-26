import Link from "next/link";
import Logo from "@/components/Logo";

/** П-1. Головна. Повну публічну сторінку зробимо на кроці 10; поки — вхід у кабінет. */
export default function Home() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 px-4 text-center">
      <Logo size={36} />
      <p className="max-w-md text-[14px] text-neutral-700">
        Платформа прямих вантажоперевезень: замовник, перевізник, відправник і одержувач працюють напряму.
      </p>
      <Link href="/login" className="btn">Увійти в кабінет</Link>
    </main>
  );
}
