/**
 * Tax copy shared by the Tax tab and the Home tax card.
 */

import type { Money } from "../../shell/format";
import { useT } from "../../shell/i18n";
import type { TaxNote } from "./api";

/**
 * The jurisdiction's own wording, most specific first.
 *
 * Each spelling is asked with `t.has`, which reports nothing: a jurisdiction
 * that does not override a line is expected, not a catalog gap.
 */
export function useTaxWords(code: string) {
  const t = useT();
  const resolve = (name: string): string | null => {
    const specific = `portfolio.${code.toLowerCase()}_${name}`;
    if (t.has(specific)) return specific;
    const neutral = `portfolio.${name}`;
    return t.has(neutral) ? neutral : null;
  };
  return {
    has: (name: string) => resolve(name) !== null,
    // A name neither spelling covers renders as its own dotted key, which is
    // what the Python side does too: a blank is invisible in review, and a key
    // on screen is a bug report that writes itself.
    say: (name: string, slots?: Record<string, string | number>) =>
      t(resolve(name) ?? `portfolio.${name}`, slots),
  };
}

/** A note's slots, its figures written the reader's own way: "2.920 €". */
export function noteSlots(
  note: TaxNote,
  money: Money,
  lang: string,
): Record<string, string> {
  const slots = { ...note.kwargs };
  if (slots.rate) slots.rate = Number(slots.rate).toLocaleString(lang);
  for (const [name, value] of Object.entries(note.amounts ?? {}))
    slots[name] = money(value, { digits: Number.isInteger(value) ? 0 : 2 }) ?? "";
  return slots;
}
