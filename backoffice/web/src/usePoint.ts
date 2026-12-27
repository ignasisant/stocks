import { useEffect, useRef, useState, type PointerEvent } from "react";

/**
 * Which of a chart's `n` columns is pointed at. A mouse reads while it is over
 * the chart; a finger taps, and what it read stays until it taps elsewhere.
 */
export function usePoint(n: number) {
  const [at, setAt] = useState<number | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  const on = at !== null;

  useEffect(() => {
    if (!on) return;
    const away = (e: globalThis.PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) setAt(null);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [on]);

  const point = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const i = Math.floor(((e.clientX - box.left) / box.width) * n);
    setAt(Math.min(n - 1, Math.max(0, i)));
  };
  const handlers = {
    ref,
    onPointerDown: point,
    onPointerMove: point,
    onPointerLeave: (e: PointerEvent<SVGSVGElement>) => {
      if (e.pointerType === "mouse") setAt(null);
    },
  };
  return { at, handlers };
}
