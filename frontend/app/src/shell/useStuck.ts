import { useEffect, useRef, useState } from "react";

/**
 * Whether a `position: sticky` bar is pinned at its `top`. Page tab bars are
 * clear at rest, so the page's backdrop runs behind them, and frosted only
 * once content scrolls under them (`data-stuck`). Read on scroll and resize,
 * one read a frame.
 */
export function useStuck<T extends HTMLElement>() {
  const bar = useRef<T>(null);
  const [stuck, setStuck] = useState(false);
  useEffect(() => {
    let frame = 0;
    const read = () => {
      frame = 0;
      const el = bar.current;
      if (!el) return;
      const pin = parseFloat(getComputedStyle(el).top) || 0;
      setStuck(scrollY > 0 && el.getBoundingClientRect().top <= pin + 1);
    };
    const queue = () => {
      if (!frame) frame = requestAnimationFrame(read);
    };
    read();
    addEventListener("scroll", queue, { passive: true });
    addEventListener("resize", queue);
    return () => {
      cancelAnimationFrame(frame);
      removeEventListener("scroll", queue);
      removeEventListener("resize", queue);
    };
  }, []);
  return [bar, stuck] as const;
}
