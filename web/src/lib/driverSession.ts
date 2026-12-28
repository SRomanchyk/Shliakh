"use client";

/**
 * Вхід водія на цьому телефоні. Після входу (код з SMS або посилання від диспетчера) запам'ятовуємо
 * особисте посилання, щоб /driver одразу відкривав «Мої рейси», без нового коду.
 */

const KEY = "shliakh-driver-session";

export function saveDriverToken(token: string) {
  try {
    localStorage.setItem(KEY, token);
  } catch {
    /* сховище недоступне — водій увійде ще раз */
  }
}

export function loadDriverToken(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

/** Забути вхід (вихід або посилання вже не діє). Якщо передано token — лише коли збережено саме його. */
export function forgetDriverToken(token?: string) {
  try {
    if (!token || localStorage.getItem(KEY) === token) localStorage.removeItem(KEY);
  } catch {
    /* не критично */
  }
}
