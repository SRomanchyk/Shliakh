"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Logo from "@/components/Logo";
import SharedOrderCard from "@/components/SharedOrderCard";
import { api, ApiError } from "@/lib/api";
import type { SharedOrder } from "@/lib/types";

/** Куди повернутися після входу чи реєстрації: картка цього замовлення в кабінеті. */
export const sharedCabinetPath = (token: string) => `/cabinet/shared/${encodeURIComponent(token)}`;

/** Сторінка за посиланням на замовлення (рішення 30.12.2026). Гість бачить коротку картку й кнопки «Увійти» /
 *  «Зареєструвати компанію»; той, хто вже ввійшов, одразу потрапляє в кабінет — до цього ж замовлення. */
export default function PublicOrderShareView() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const [data, setData] = useState<SharedOrder | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api<SharedOrder>(`share/${encodeURIComponent(token)}`)
      .then((d) => {
        if (!alive) return;
        if (d.viewer?.has_company) router.replace(sharedCabinetPath(token));
        else setData(d);
      })
      .catch((e) => alive && setProblem(e instanceof ApiError ? e.message : "Немає зв’язку із сервером."));
    return () => {
      alive = false;
    };
  }, [token, router]);

  const next = encodeURIComponent(sharedCabinetPath(token));
  return (
    <div className="min-h-screen bg-neutral-50">
      <header className="bg-plum text-white">
        <div className="mx-auto flex h-10 max-w-3xl items-center gap-3 px-3">
          <Link href="/" aria-label="Шлях — на головну"><Logo light size={20} /></Link>
          <span className="text-[12px] text-white/80">замовлення на перевезення</span>
        </div>
      </header>
      <main className="mx-auto flex max-w-3xl flex-col gap-3 p-3 sm:p-4">
        {problem && (
          <section className="sheet text-[14px]">
            <p role="alert">{problem}</p>
            <p className="mt-2 text-[12px] text-quiet">
              Інші замовлення перевізники бачать у кабінеті на карті й у «Доступних замовленнях».
            </p>
          </section>
        )}
        {!data && !problem && <p className="p-4 text-quiet">Завантаження…</p>}
        {data && (
          <>
            <SharedOrderCard d={data} />
            <section className="sheet flex flex-col gap-2 text-[13px]">
              {data.viewer && !data.viewer.has_company ? (
                <p role="status">{data.viewer.reason}</p>
              ) : (
                <>
                  <h2 className="text-[15px] font-semibold">
                    {data.offer ? "Погоджуєтеся на ці умови?" : "Хочете взяти ці рейси?"}
                  </h2>
                  <p className="text-neutral-700">
                    {data.offer
                      ? "Увійдіть у кабінет своєї компанії й натисніть «Погоджуюсь» — договір-заявка з’явиться одразу."
                      : "Увійдіть у кабінет своєї компанії й запропонуйте ставку та кількість рейсів."}{" "}
                    Компанії, якої ще немає на платформі, — зареєструйтеся: після входу чи реєстрації ви повернетеся до
                    цього замовлення.
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <Link href={`/login?next=${next}`} className="btn h-9 px-4">Увійти</Link>
                    <Link href={`/register?next=${next}`} className="btn-secondary h-9 px-4">
                      Зареєструвати компанію й запропонувати
                    </Link>
                  </div>
                  <p className="text-[12px] text-quiet">
                    Пропонувати й погоджуватися можна після акредитації компанії, як і всім перевізникам на платформі:
                    реєстрація → документи в розділі «Компанія» → перевірка оператора. Збережіть це посилання.
                  </p>
                </>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
