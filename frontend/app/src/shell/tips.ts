/**
 * A line to learn something from while a slow page loads.
 *
 * "Slow, but still going" tells a reader nothing they can use; a fact about
 * what is loading does ("P/E = price ÷ earnings per share" while the
 * financial statements come in). Each kind of request (`activity.*`) has its
 * own pool, and every pool ends with the ones that fit any wait.
 *
 * A browser goes through a whole pool before it sees a line again: the seen
 * keys sit in `localStorage`, and a pool read to the end starts over.
 */

import { useEffect, useState } from "react";

/** How long one line stays before the next: time to read two lines twice. */
export const TIP_MS = 9000;

const SEEN = "ag.tips.seen";

const BOOK = [
  "tip.cap",
  "tip.halve",
  "tip.rule72",
  "tip.fees",
  "tip.diversify",
  "tip.twr",
  "tip.rebalance",
];
const PRICES = ["tip.split", "tip.spread", "tip.hours", "tip.adjusted"];
const FUNDAMENTALS = [
  "tip.per",
  "tip.ev",
  "tip.fcf",
  "tip.buyback",
  "tip.roe",
  "tip.payout",
];
const INSIDERS = ["tip.lynch", "tip.form4", "tip.plans"];
const EARNINGS = ["tip.expectations", "tip.guidance"];
const PULSE = ["tip.vix", "tip.ma200"];
const ANY = ["tip.anchor"];

const POOLS: Record<string, string[]> = {
  "activity.book": BOOK,
  "activity.prices": PRICES,
  "activity.fundamentals": FUNDAMENTALS,
  "activity.insiders": INSIDERS,
  "activity.earnings": EARNINGS,
  "activity.pulse": PULSE,
};

/** Every line, for a wait that is not one of the kinds above. */
export const ALL_TIPS = [
  ...BOOK,
  ...PRICES,
  ...FUNDAMENTALS,
  ...INSIDERS,
  ...EARNINGS,
  ...PULSE,
  ...ANY,
];

export function poolFor(kind: string): string[] {
  const own = POOLS[kind];
  return own ? [...own, ...ANY] : ALL_TIPS;
}

function readSeen(store: Storage): string[] {
  try {
    const parsed: unknown = JSON.parse(store.getItem(SEEN) ?? "[]");
    return Array.isArray(parsed) ? parsed.filter((k) => typeof k === "string") : [];
  } catch {
    return [];
  }
}

/**
 * The next line of `kind`'s pool this browser has not seen, marked seen. A
 * pool seen to the end is forgotten and starts over. Storage that throws
 * still gets a line, the first one.
 */
export function nextTip(kind: string, storage?: Storage): string {
  const pool = poolFor(kind);
  try {
    const store = storage ?? window.localStorage;
    let seen = readSeen(store);
    let key = pool.find((k) => !seen.includes(k));
    if (key === undefined) {
      seen = seen.filter((k) => !pool.includes(k));
      key = pool[0] as string;
    }
    store.setItem(SEEN, JSON.stringify([...seen, key]));
    return key;
  } catch {
    return pool[0] as string;
  }
}

/**
 * The line to show for a wait on `kind`, moving on every `TIP_MS`; null while
 * `active` is false. A new kind gets a line from its own pool at once.
 */
export function useTip(kind: string, active: boolean): string | null {
  const [tip, setTip] = useState<string | null>(null);
  useEffect(() => {
    if (!active) {
      setTip(null);
      return;
    }
    setTip(nextTip(kind));
    const id = window.setInterval(() => setTip(nextTip(kind)), TIP_MS);
    return () => window.clearInterval(id);
  }, [kind, active]);
  return tip;
}
