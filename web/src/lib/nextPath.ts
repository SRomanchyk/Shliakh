/** Куди повернути людину після входу чи реєстрації (?next=/cabinet/...). Лише шлях на цьому ж сайті:
 *  адреси на кшталт «//чужий.сайт» чи «https://…» відкидаємо, щоб посиланням не виводили на чужі сторінки. */
export function safeNext(raw: string | null | undefined): string | null {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/\\")) return null;
  return raw;
}

/** ?next= з адреси поточної сторінки (лише в браузері). */
export function nextFromLocation(): string | null {
  if (typeof window === "undefined") return null;
  return safeNext(new URLSearchParams(window.location.search).get("next"));
}
