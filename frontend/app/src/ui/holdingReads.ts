/**
 * What more than one page reads about a single name: today's quote and the
 * reader's buy checklist against it, the latter already in words.
 *
 * Plan › Reglas, the ticker page and the review all show the same checklist
 * line the same way, so the wording lives here rather than in one of them.
 * The ticker page keeps its own fetchers (`pages/ticker/data`), typed with
 * its fuller hand-written shapes; these two answer the same routes.
 */

import type { EntryCheck, EntryFit, Quote } from "../api.gen";
import { get } from "../shell/api";
import { decimal, percent } from "../shell/format";

const at = (ticker: string) => `/ticker/${encodeURIComponent(ticker)}`;

export const getQuote = (ticker: string, base: string) =>
  get<Quote>(`${at(ticker)}/quote`, { base });

type Say = (key: string, values?: Record<string, string | number>) => string;

/** One checklist line: `value` in the line's own unit, null when the feed lacks it. */
type EntryLine = {
  rule: string;
  level: number;
  value: number | null;
  state: "pass" | "fail" | "unknown";
};

/** The generated shape, with `state` narrowed to the three the route writes. */
type Fit = Omit<EntryFit, "lines"> & {
  lines: (Omit<EntryCheck, "state"> & Pick<EntryLine, "state">)[];
};

export const getEntryFit = (ticker: string) => get<Fit>(`${at(ticker)}/entry`);

// Entry checklist lines read in percent (`portfolio.entry.RULES`); the rest
// are multiples.
const ENTRY_PCT = new Set([
  "revenue_growth_min",
  "op_margin_min",
  "fcf_yield_min",
  "roic_min",
  "dilution_max",
  "dividend_yield_min",
  "weight_max",
]);

/** A figure in a checklist line's own unit: "2.5%" for a yield, "30×" for a P/E. */
export function entryFigure(rule: string, value: number, lang: string): string {
  const digits = Number.isInteger(value) ? 0 : 1;
  return ENTRY_PCT.has(rule)
    ? percent(value, { lang, digits, points: true })
    : `${decimal(value, { lang, digits })}×`;
}

/** One entry checklist line as the reader wrote it: "fwd P/E ≤ 30×". */
export function entryText(
  line: Pick<EntryLine, "rule" | "level">,
  t: Say,
  lang: string,
): string {
  return t(`review.entry_rule_${line.rule}`, {
    level: entryFigure(line.rule, line.level, lang),
  });
}

/**
 * The buy checklist on a name in words, line by line against today
 * (`/ticker/{s}/entry`); null when the reader has none.
 */
export function checklistLines(
  fit: { set: boolean; lines: EntryLine[] },
  t: Say,
  lang: string,
):
  | {
      rule: string;
      level: number;
      text: string;
      shown: string | null;
      state: EntryLine["state"];
    }[]
  | null {
  if (!fit.set || !fit.lines.length) return null;
  return fit.lines.map((line) => ({
    rule: line.rule,
    level: line.level,
    text: entryText(line, t, lang),
    shown: line.value === null ? null : entryFigure(line.rule, line.value, lang),
    state: line.state,
  }));
}
