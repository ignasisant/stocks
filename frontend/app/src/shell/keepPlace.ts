/**
 * Keep what the reader is looking at where it is while the page around it
 * changes height.
 *
 * A page fills in as it is read: a card above answers and swaps its
 * placeholder for its figures, one that answered "nothing" gives its room
 * back, the assistant opens and everything reflows narrower. Each of those
 * moves all that sits below it, and the card being read slides away under
 * the reader's eyes.
 *
 * The browser's scroll anchoring does not cover it. It anchors on a node,
 * and a placeholder's nodes are exactly what goes when its card lands — the
 * anchor dies on the frame it was needed (measured on the company page:
 * 400px of drift with anchoring on) — and not every browser anchors at all.
 * So the page keeps its own place: each time the reader stops scrolling, the
 * block they are on is noted with where it sits on screen, and when the page
 * changes size it is scrolled by however far that block moved. That happens
 * before the frame paints, so nothing is seen to jump.
 *
 * Never against the reader. While they scroll, or have a finger on the
 * glass, nothing is put back; where they stop is the new place. A press
 * inside a block makes it the one kept, so a fold they open or close moves
 * what is under it and not the heading under their finger. At the very top
 * nothing is kept: a page that scrolled itself as its first cards arrive
 * would push its own header off screen. And a hold already on the page's
 * scroll (`shell/settle`) is left to finish — two loops would each put the
 * page back where the other did not want it.
 */

import { type RefObject, useEffect } from "react";
import { onPageFree, pageHeld } from "./settle";

/** A block as it sits on screen: its edges from the viewport's top. */
export type Box = {
  top: number;
  bottom: number;
  /** Drawn, not a placeholder still waiting for its answer. */
  loaded: boolean;
};

/** No scroll for this long and the reader has stopped: where they are is noted. */
const IDLE_MS = 100;

/** How a reader acts on a block: by pointer, by a click however made, by key. */
const ACTS = ["pointerdown", "click", "keydown"] as const;

/** What a block still waiting for its answer holds (`Loading.tsx`). */
const WAITING = ".ag-skeleton, .ag-skeleton-row";

/**
 * A drawn block with this share of the screen is one being read; less and it
 * is an edge passing by, and keeping it would move the placeholder the
 * reader is actually watching fill in.
 */
const READ = 0.1;

/**
 * Among blocks of a kind, the first in reading order showing at least this
 * share of what the largest shows is the one kept: what changes under it
 * then runs down the page, the way a page fills in. Only a block that
 * clearly takes more of the screen wins over one above it.
 */
const LEAD = 0.5;

/** Drawn as a whole, never looked into: their own parts are rows, not blocks. */
const WHOLE = new Set(["TABLE", "SVG", "CANVAS", "UL", "OL", "DL", "P", "PRE", "FORM"]);

/** A block with more parts than this is a list by another name. */
const MAX_PARTS = 40;

/** How deep under the page a block is looked for. */
const MAX_DEPTH = 12;

/**
 * The boxes that hold the reader's place, best first, as indexes into
 * `boxes`: only those on screen; those being read before those still loading
 * or barely in view; within each, the leading one (`LEAD`), then by how much
 * of the screen each takes. More than one, because the first may be gone by
 * the time it is needed — a placeholder whose answer was "nothing".
 */
export function keepers(boxes: readonly Box[], height: number): number[] {
  const seen = boxes
    .map((box, index) => {
      const shown = Math.min(box.bottom, height) - Math.max(box.top, 0);
      return { index, shown, read: box.loaded && shown >= height * READ };
    })
    .filter((one) => one.shown > 0);
  const ranked = (group: typeof seen) => {
    const most = Math.max(0, ...group.map((one) => one.shown));
    const lead = group.find((one) => one.shown >= most * LEAD);
    const rest = group
      .filter((one) => one !== lead)
      .sort((a, b) => b.shown - a.shown || a.index - b.index);
    return lead ? [lead, ...rest] : rest;
  };
  return [
    ...ranked(seen.filter((one) => one.read)),
    ...ranked(seen.filter((one) => !one.read)),
  ].map((one) => one.index);
}

/** Taking room on the page: not removed, and not `display: none`. */
function drawn(el: Element): boolean {
  return el.isConnected && el.getClientRects().length > 0;
}

/**
 * The blocks on screen under `root`: what is left once everything taller
 * than the screen has been opened into its parts. A page is one tall column
 * of sections of cards, whatever each screen calls them, and the part of it
 * that fits the screen is the one a reader has their eyes on. A placeholder
 * is never opened: its rows go when the answer lands.
 */
function blocksOnScreen(root: Element, height: number): { el: Element; box: Box }[] {
  const found: { el: Element; box: Box }[] = [];
  const visit = (el: Element, depth: number) => {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      // `display: contents` takes no box of its own, but its children do.
      if (el.childElementCount && getComputedStyle(el).display === "contents") {
        for (const child of el.children) visit(child, depth + 1);
      }
      return;
    }
    if (rect.bottom <= 0 || rect.top >= height) return;
    // Pinned to the screen, it sits still whatever the page does: keeping it
    // keeps nothing.
    const position = getComputedStyle(el).position;
    if (position === "sticky" || position === "fixed") return;
    const waits = el.matches(WAITING);
    const keep = () => {
      const loaded = !waits && el.querySelector(WAITING) === null;
      found.push({ el, box: { top: rect.top, bottom: rect.bottom, loaded } });
    };
    const opens =
      !waits &&
      rect.height > height &&
      depth < MAX_DEPTH &&
      el.childElementCount > 0 &&
      el.childElementCount <= MAX_PARTS &&
      !WHOLE.has(el.tagName.toUpperCase());
    if (!opens) return keep();
    const before = found.length;
    for (const child of el.children) visit(child, depth + 1);
    // Tall, but none of its parts on screen (the gap between two): itself.
    if (found.length === before) keep();
  };
  visit(root, 0);
  return found;
}

/** What keeping a place needs of a page: where its blocks are, and a way to scroll it. */
export type Screen<T> = {
  /** How far the page is scrolled. */
  y: () => number;
  height: () => number;
  /** The blocks on screen now, in reading order. */
  blocks: () => { el: T; box: Box }[];
  /** Where a block's top sits now, or null once it is gone. */
  top: (el: T) => number | null;
  scrollBy: (top: number) => void;
  /** A hold on the page's scroll is in force (`shell/settle`). */
  held: () => boolean;
};

/**
 * The place kept on one page: told what happens to it, it scrolls the page
 * back when the block being read has moved. Apart from the DOM so the rules
 * can be tested where nothing is laid out (`useKeptPlace` is the wiring).
 */
export function placeKeeper<T>(screen: Screen<T>) {
  let pins: { el: T; top: number }[] = [];
  /** The scroll the page is known to be at: ours, or noted. */
  let y = screen.y();
  /** The block the reader pressed since they last scrolled. */
  let chosen: T | null = null;
  let moving = false;
  let touching = false;

  const note = () => {
    y = screen.y();
    pins = [];
    if (y < 1) return;
    const blocks = screen.blocks();
    const order = keepers(
      blocks.map((one) => one.box),
      screen.height(),
    );
    pins = order.map((index) => {
      const { el, box } = blocks[index]!;
      return { el, top: box.top };
    });
    const top = chosen === null ? null : screen.top(chosen);
    if (chosen !== null && top !== null) pins.unshift({ el: chosen, top });
  };

  /** How far the block being kept is from where it was noted, if it is still there. */
  const moved = (): number | null => {
    for (const pin of pins) {
      const top = screen.top(pin.el);
      if (top !== null) return top - pin.top;
    }
    return null;
  };
  /** Put back what moved, then note the place again. */
  const restore = () => {
    const by = moved();
    if (by !== null && Math.abs(by) >= 1) screen.scrollBy(by);
    note();
  };

  return {
    /** Where the reader is now is the place to keep. */
    note,
    /**
     * The page changed size: put back what moved, then note the place again —
     * what was a placeholder a moment ago may now be the card being read,
     * and the next change is measured from it.
     */
    keep() {
      if (touching || moving || screen.held()) return;
      restore();
    },
    /**
     * The page scrolled. False when it is where `keep` left it — our own
     * step, or the browser's anchoring already counted there; true when it
     * is the reader's, and nothing is put back until they stop (`stopped`).
     *
     * A reader's scroll takes the kept block with it, by as much as the page
     * went. From a page at rest, a scroll that followed a change to the page
     * — the same way as the block was pushed, and no further — is the
     * browser's own anchoring: it holds a node of its choosing, and can leave
     * the block being read short of where it was. That one is not the
     * reader's, and the rest is put back. Anything else is theirs or the
     * app's own (a new page opened at its top), and is left alone.
     */
    scrolled(): boolean {
      const now = screen.y();
      const by = now - y;
      if (Math.abs(by) < 1) return false;
      if (!moving && !touching && !screen.held() && now >= 1) {
        const went = moved();
        // How far the page itself carried the block, scroll aside.
        const pushed = went === null ? 0 : went + by;
        if (
          Math.abs(pushed) >= 1 &&
          Math.sign(pushed) === Math.sign(by) &&
          Math.abs(by) <= Math.abs(pushed) + 1
        ) {
          restore();
          return false;
        }
      }
      moving = true;
      return true;
    },
    stopped() {
      moving = false;
      chosen = null;
      note();
    },
    /** The reader pressed inside a block: that one is kept until they scroll. */
    pressed(el: T) {
      moving = false;
      chosen = el;
      note();
    },
    touch(down: boolean) {
      touching = down;
    },
    /**
     * A hold on the page's scroll ended: it left the page where it should
     * be. What it kept there (`kept`) stays the block to keep until the
     * reader scrolls — the section a tab jumped to, not the first card in it
     * that happens to have loaded.
     */
    freed(kept: T | null = null) {
      if (moving) return;
      if (kept !== null) chosen = kept;
      note();
    },
  };
}

/**
 * Keep the reader's place on the page under `root` (see the module's note).
 * For a page that scrolls with the window.
 */
export function useKeptPlace(root: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const page = root.current;
    if (!page || typeof ResizeObserver === "undefined") return;
    const blocks = () => blocksOnScreen(page, window.innerHeight);
    const place = placeKeeper<Element>({
      y: () => window.scrollY,
      height: () => window.innerHeight,
      blocks,
      top: (el) => (drawn(el) ? el.getBoundingClientRect().top : null),
      scrollBy: (top) => window.scrollBy({ top, behavior: "instant" }),
      held: pageHeld,
    });
    let timer = 0;

    const scrolled = () => {
      if (!place.scrolled()) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(place.stopped, IDLE_MS);
    };
    // A press, a click however it was made, a key in a field: what the
    // reader is acting on is the block to keep.
    const pressed = (event: Event) => {
      const at = event.target instanceof Element ? event.target : null;
      if (!at || !page.contains(at)) return;
      const block = blocks().find((one) => one.el.contains(at))?.el;
      if (!block) return;
      window.clearTimeout(timer);
      place.pressed(block);
    };
    const touched = (event: TouchEvent) => {
      place.touch(event.type === "touchstart" || (event.touches?.length ?? 0) > 0);
    };

    const freed = onPageFree(place.freed);
    const watch = new ResizeObserver(place.keep);
    watch.observe(page);
    // What sits above the page — a banner, the shell's own bars — moves it
    // without changing its size.
    watch.observe(document.body);
    const quiet = { passive: true, capture: true } as const;
    window.addEventListener("scroll", scrolled, { passive: true });
    for (const kind of ACTS) window.addEventListener(kind, pressed, quiet);
    window.addEventListener("touchstart", touched, quiet);
    window.addEventListener("touchend", touched, quiet);
    window.addEventListener("touchcancel", touched, quiet);
    place.note();
    return () => {
      freed();
      watch.disconnect();
      window.clearTimeout(timer);
      window.removeEventListener("scroll", scrolled);
      for (const kind of ACTS) window.removeEventListener(kind, pressed, quiet);
      window.removeEventListener("touchstart", touched, quiet);
      window.removeEventListener("touchend", touched, quiet);
      window.removeEventListener("touchcancel", touched, quiet);
    };
  }, [root]);
}
