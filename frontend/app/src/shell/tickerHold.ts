/**
 * Press and hold a ticker, anywhere it is written, for what can be done with
 * it: the shortcut past opening its page and finding the "More" menu there.
 *
 * One set of listeners on the document rather than one per cell: a table has a
 * hundred links and the page must cost what it did. What counts as a ticker is
 * any link to its page (`tickerOf`), so a new surface has it for free.
 *
 * Touch only, and never the only way: a mouse keeps the browser's own menu
 * ("open in a new tab"), and everything here is on the ticker's page too.
 */

import { useEffect, useRef } from "react";

/** Long enough not to be a slow tap; the system's own menus wait about as long. */
const HOLD_MS = 450;

/** How far, in CSS pixels, a resting finger may drift and still be resting. */
const SLOP = 10;

/** After the hold fires, the lift's own click must not open the page as well. */
const CLICK_MS = 700;

/**
 * The ticker a link stands for, or null for any other: a section of the ticker
 * page already on screen links to the same address and is not a name to act on.
 */
export function tickerOf(href: string, here: string): string | null {
  const read = (address: string) => {
    const url = new URL(address, "http://app");
    if (!/\/ticker\/?$/.test(url.pathname)) return null;
    return url.searchParams.get("ticker")?.trim() || null;
  };
  const ticker = read(href);
  return ticker && ticker !== read(here) ? ticker : null;
}

export function useTickerHold(
  onHold: (ticker: string) => void,
  /** A finger landed on a ticker: the moment to fetch what the hold opens. */
  onRest: () => void,
): void {
  const calls = useRef({ onHold, onRest });
  calls.current = { onHold, onRest };

  useEffect(() => {
    let resting: { id: number; x: number; y: number; timer: number } | null = null;
    let heldAt = -Infinity;
    let touched = -Infinity;

    const settle = () => {
      if (resting) window.clearTimeout(resting.timer);
      resting = null;
    };
    const down = (event: PointerEvent) => {
      settle();
      if (event.pointerType === "mouse" || !event.isPrimary) return;
      touched = performance.now();
      const link = (event.target as Element | null)?.closest?.("a[href]");
      const ticker =
        link && tickerOf(link.getAttribute("href") ?? "", window.location.href);
      if (!ticker) return;
      calls.current.onRest();
      const timer = window.setTimeout(() => {
        resting = null;
        heldAt = performance.now();
        navigator.vibrate?.(8);
        calls.current.onHold(ticker);
      }, HOLD_MS);
      resting = { id: event.pointerId, x: event.clientX, y: event.clientY, timer };
    };
    const move = (event: PointerEvent) => {
      if (!resting || event.pointerId !== resting.id) return;
      const far = Math.hypot(event.clientX - resting.x, event.clientY - resting.y);
      if (far > SLOP) settle();
    };
    const up = () => {
      settle();
      // From the lift, however long the finger stayed down after the menu came.
      if (performance.now() - heldAt < 60_000 && heldAt > touched)
        heldAt = performance.now();
    };
    // The click a lift sends to the link under it, once. Some lifts send none:
    // a finger down again since is a press of its own, on the menu.
    const click = (event: MouseEvent) => {
      if (heldAt < touched || performance.now() - heldAt > CLICK_MS) return;
      heldAt = -Infinity;
      event.preventDefault();
      event.stopPropagation();
    };
    // Android's own link menu comes at the same moment as this one.
    const menu = (event: Event) => {
      const link = (event.target as Element | null)?.closest?.("a[href]");
      const byTouch = resting !== null || heldAt > touched;
      if (
        byTouch &&
        link &&
        tickerOf(link.getAttribute("href") ?? "", window.location.href)
      )
        event.preventDefault();
    };
    // A scroll that starts under the finger ends the press.
    const options = { capture: true, passive: true } as const;
    // The system's own link preview steps aside only where this menu comes.
    document.documentElement.dataset.hold = "";
    document.addEventListener("pointerdown", down, options);
    document.addEventListener("pointermove", move, options);
    document.addEventListener("pointerup", up, options);
    document.addEventListener("pointercancel", up, options);
    document.addEventListener("click", click, true);
    document.addEventListener("contextmenu", menu, true);
    return () => {
      settle();
      delete document.documentElement.dataset.hold;
      document.removeEventListener("pointerdown", down, options);
      document.removeEventListener("pointermove", move, options);
      document.removeEventListener("pointerup", up, options);
      document.removeEventListener("pointercancel", up, options);
      document.removeEventListener("click", click, true);
      document.removeEventListener("contextmenu", menu, true);
    };
  }, []);
}

/** What the menu sends the ticker's page to open on arrival. */
export type Wanted = "alerts" | "trade";

/** A page that could not open it by now never will: not on the next visit. */
const WANTED_MS = 30_000;

let wanted: { ticker: string; what: Wanted; at: number } | null = null;

export function wantOnTicker(ticker: string, what: Wanted): void {
  wanted = { ticker, what, at: Date.now() };
}

/** What was asked of `ticker`, kept until `doneOnTicker`; another name's is dropped. */
export function wantedOnTicker(ticker: string): Wanted | null {
  if (wanted && (wanted.ticker !== ticker || Date.now() - wanted.at > WANTED_MS))
    wanted = null;
  return wanted?.what ?? null;
}

export function doneOnTicker(): void {
  wanted = null;
}
