/**
 * Hide my amounts: the reader's money and holding sizes read `•••` until they
 * say otherwise, for a screen looked at on a train or shown to somebody.
 *
 * What is hidden is the size of the book, by the rule a shared answer already
 * follows (`stocks/chat/share_mask.py`): amounts and share counts go;
 * percentages, tickers and dates stay. A market figure (a quote, a company's
 * revenue) says nothing about the reader and stays too, except inside prose the
 * server wrote, where telling the two apart would mean reading the sentence.
 *
 * Kept on the device, not the account: it answers where this screen is being
 * looked at. Read once at load, so a reload never flashes the figures first.
 */

import { useSyncExternalStore } from "react";

export const MASK = "•••";

const KEY = "ag.amounts.hidden";

function stored(): boolean {
  try {
    return window.localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

let hidden = stored();

/** For the stylesheet, which covers the amounts that sit in a field. */
function mark(): void {
  if (typeof document === "undefined") return;
  if (hidden) document.documentElement.dataset.amounts = "hidden";
  else delete document.documentElement.dataset.amounts;
}
mark();

const readers = new Set<() => void>();

function tell(next: boolean): void {
  if (next === hidden) return;
  hidden = next;
  mark();
  for (const read of readers) read();
}

// Another tab of the app follows: hidden in one and plain in the next is not hidden.
if (typeof window !== "undefined")
  window.addEventListener?.("storage", (event) => {
    if (event.key === KEY || event.key === null) tell(stored());
  });

/** Whether amounts are hidden, for a formatter. A component asks the hook. */
export function amountsHidden(): boolean {
  return hidden;
}

export function hideAmounts(next: boolean): void {
  try {
    window.localStorage.setItem(KEY, next ? "1" : "0");
  } catch {
    // Storage blocked: it holds for this visit.
  }
  tell(next);
}

function subscribe(read: () => void): () => void {
  readers.add(read);
  return () => readers.delete(read);
}

export function useAmountsHidden(): boolean {
  return useSyncExternalStore(subscribe, amountsHidden, amountsHidden);
}

// `share_mask.py`'s patterns, so an answer hidden here reads as its shared copy.
const NUM =
  "[+\\-−]?(?:\\d{1,3}(?:[.,\\s]\\d{3})+(?:[.,]\\d+)?|\\d+(?:[.,]\\d+)?)" +
  "(?:\\s?(?:k|K|M|mil|millones|bn|B)\\b)?";
const CURRENCY = "(?:US\\$|€|\\$|£|EUR|USD|GBP|CHF|JPY|CAD|AUD|SEK|NOK|DKK)";
const UNITS =
  "(?:acci[oó]n(?:es)?|participaci[oó]n(?:es)?|t[ií]tulos?|azion[ei]|quot[ae]|" +
  "shares?|units?|unidades|uds?\\.?|BTC|ETH|SOL|monedas|coins?)";
const BEFORE = new RegExp(`(${CURRENCY}\\s?)${NUM}`, "g");
const AFTER = new RegExp(`${NUM}(\\s?${CURRENCY})(?![A-Za-z])`, "g");
const HOLDING = new RegExp(`${NUM}(\\s${UNITS})(?![A-Za-z])`, "gi");

/** Prose with its money and holding sizes as `•••`, whether or not they are hidden. */
export function maskText(text: string): string {
  return text
    .replace(BEFORE, `$1${MASK}`)
    .replace(AFTER, `${MASK}$1`)
    .replace(HOLDING, `${MASK}$1`);
}

/** Prose the server wrote about the book, as the reader may see it now. */
export function prose(text: string): string {
  return hidden ? maskText(text) : text;
}
