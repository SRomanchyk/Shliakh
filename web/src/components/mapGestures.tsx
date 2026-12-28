"use client";

/* Карта на телефоні «як Google Maps на сайтах»: одним пальцем гортається сторінка,
   карту рухають і масштабують двома пальцями. Спроба посунути карту одним пальцем
   показує підказку «Рухайте карту двома пальцями». Без нових пакетів — власний обробник
   поверх Leaflet. На комп'ютері (миша) поведінка не змінюється: тягнути мишею можна.

   Як це працює. Leaflet сам дозволяє браузеру гортати сторінку, коли перетягування карти
   вимкнене (CSS `touch-action: pan-x pan-y` на контейнері), а щипок двома пальцями
   (`touchZoom`) і масштабує, і рухає карту за серединою між пальцями. Тож на сенсорному
   екрані ми вимикаємо `dragging`, а вмикаємо його назад, щойно карти торкається миша. */

import { useCallback, useEffect, useRef, useState } from "react";
import type { L } from "@/lib/leaflet";

const HINT_MS = 1500;

/** Сенсорний пристрій без миші (телефон, планшет). */
function touchFirst(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.("(hover: none) and (pointer: coarse)").matches;
}

/** Підключити поведінку до карти. `wrapper` — елемент навколо контейнера карти.
 *  Повертає функцію, що все прибирає (викликати перед `map.remove()`). */
export function twoFingerPan(map: L, wrapper: HTMLElement, onHint: (show: boolean) => void): () => void {
  let timer: ReturnType<typeof setTimeout> | null = null;
  const hide = () => {
    if (timer) clearTimeout(timer);
    timer = null;
    onHint(false);
  };
  if (touchFirst()) map.dragging.disable();

  // Фаза перехоплення на обгортці — спрацьовує раніше, ніж обробники Leaflet на самій карті.
  const onPointerDown = (e: PointerEvent) => {
    if (e.pointerType === "mouse") {
      if (!map.dragging.enabled()) map.dragging.enable();
    } else if (e.pointerType === "touch" && map.dragging.enabled()) {
      // Ноутбук із сенсорним екраном: після дотику пальцем — поведінка телефона
      map.dragging.disable();
    }
  };
  const onTouchStart = (e: TouchEvent) => {
    if (e.touches.length > 1) hide();
  };
  const onTouchMove = (e: TouchEvent) => {
    if (e.touches.length !== 1 || map.dragging.enabled()) return;
    onHint(true);
    if (timer) clearTimeout(timer);
    timer = setTimeout(hide, HINT_MS);
  };

  wrapper.addEventListener("pointerdown", onPointerDown, true);
  wrapper.addEventListener("touchstart", onTouchStart, { capture: true, passive: true });
  wrapper.addEventListener("touchmove", onTouchMove, { capture: true, passive: true });
  return () => {
    wrapper.removeEventListener("pointerdown", onPointerDown, true);
    wrapper.removeEventListener("touchstart", onTouchStart, true);
    wrapper.removeEventListener("touchmove", onTouchMove, true);
    if (timer) clearTimeout(timer);
  };
}

/** Для компонента карти: `attach(map, wrapper)` після створення карти, `detach()` перед `map.remove()`,
 *  `<GestureHint show={hint} />` — усередині обгортки (position: relative). */
export function useTwoFingerPan() {
  const [hint, setHint] = useState(false);
  const cleanup = useRef<(() => void) | null>(null);
  const detach = useCallback(() => {
    cleanup.current?.();
    cleanup.current = null;
    setHint(false);
  }, []);
  const attach = useCallback((map: L, wrapper: HTMLElement | null) => {
    cleanup.current?.();
    cleanup.current = wrapper ? twoFingerPan(map, wrapper, setHint) : null;
  }, []);
  useEffect(() => () => cleanup.current?.(), []);
  return { hint, attach, detach };
}

/** Напівпрозора підказка поверх карти; не заважає дотикам. */
export function GestureHint({ show }: { show: boolean }) {
  return (
    <div
      aria-hidden={!show}
      className={`pointer-events-none absolute inset-0 z-[1000] flex items-center justify-center bg-black/45 p-4 text-center text-[15px] font-semibold text-white transition-opacity duration-200 ${
        show ? "opacity-100" : "opacity-0"
      }`}
    >
      Рухайте карту двома пальцями
    </div>
  );
}
