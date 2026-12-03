/**
 * Numbers and verdicts as this page prints them. A null in is the caller's
 * "n/a" out — never a zero.
 */

import { type ChipSpec, type Tone, toneOf } from "../../ui/Kpi";
import { parseDay } from "../home/format";
import type { EntryCheck, Review, Verdict } from "./types";
import { decimal, isNum, money, percent } from "../../shell/format";
import { formatter } from "../../shell/numbers";

/** A line the copy quotes: as few decimals as it needs (5 %, 0,25 %). */
export function line(value: number, lang: string): string {
  return formatter(lang, { style: "percent", maximumFractionDigits: 2 }).format(value);
}

/** The row's quote currency when it is not the page's; null when it is or is unknown. */
export function foreign(row: { currency: string | null }, base: string): string | null {
  return row.currency && row.currency !== base ? row.currency : null;
}

/** The KPIs a row carries, in display order (`stocks.analysis.review.SHOWN`). */
export const SHOWN = [
  "pe_fwd",
  "pe_owner",
  "growth_pe",
  "fcf_yield",
  "owner_fcf_yield",
  "implied_growth",
  "ev_ebitda",
  "roic",
  "roic_ex_goodwill",
  "op_margin",
  "moat",
  "revenue_cagr",
  "share_dilution",
  "net_debt_ebitda",
  "ev_sales",
  "revenue_growth",
  "fcf_margin",
  "runway_years",
  "pe_ttm",
  "pb",
  "roe",
  "ptbv",
  "rotce",
  "dividend_yield",
  "payout_ratio",
] as const;

/**
 * The few a map dot's tooltip carries: price, price for growth, cash, returns.
 * Each slot prints the figure the score read, not the plain one beside it: a
 * tooltip showing 12x under a price marked on 22x, or "ROIC ≥ 25%" over a
 * ROIC of 9%, explains nothing. `first` takes the first key the row has;
 * `best` the larger, as the engine does with the return past goodwill.
 */
const TIP: readonly { keys: readonly string[]; take: "first" | "best" }[] = [
  { keys: ["pe_owner", "pe_fwd"], take: "first" },
  { keys: ["growth_pe"], take: "first" },
  { keys: ["owner_fcf_yield", "fcf_yield"], take: "first" },
  { keys: ["roic", "roic_ex_goodwill"], take: "best" },
  { keys: ["op_margin"], take: "first" },
  { keys: ["revenue_growth"], take: "first" },
];

/** The tooltip's figures, printed, the ones the feed lacked left out. */
export function tipFigures(
  metrics: Record<string, number | null>,
  lang: string,
): { key: string; value: string }[] {
  return TIP.flatMap(({ keys, take }) => {
    const have = keys.filter((one) => isNum(metrics[one]));
    const key =
      take === "best"
        ? have.reduce<string | undefined>(
            (top, one) =>
              top === undefined || (metrics[one] ?? 0) > (metrics[top] ?? 0)
                ? one
                : top,
            undefined,
          )
        : have[0];
    const value = key ? metric(key, metrics[key], lang) : null;
    return key && value !== null ? [{ key, value }] : [];
  });
}

/** The ones the KPI catalog lacks; their words are `review.metric_<key>`. */
export const OWN_LABEL = new Set<string>([
  "pe_owner",
  "growth_pe",
  "owner_fcf_yield",
  "implied_growth",
  "roic_ex_goodwill",
  "revenue_growth",
  "fcf_margin",
  "runway_years",
  "dividend_yield",
  "payout_ratio",
  "ptbv",
  "rotce",
]);

/** The KPIs a row carries, each in its own unit. */
const UNITS: Record<string, "pct" | "x" | "score" | "years"> = {
  pe_fwd: "x",
  pe_owner: "x",
  pe_ttm: "x",
  pb: "x",
  ptbv: "x",
  growth_pe: "x",
  ev_ebitda: "x",
  ev_sales: "x",
  net_debt_ebitda: "x",
  fcf_yield: "pct",
  owner_fcf_yield: "pct",
  implied_growth: "pct",
  roic: "pct",
  roic_ex_goodwill: "pct",
  op_margin: "pct",
  revenue_cagr: "pct",
  share_dilution: "pct",
  revenue_growth: "pct",
  fcf_margin: "pct",
  roe: "pct",
  rotce: "pct",
  dividend_yield: "pct",
  payout_ratio: "pct",
  moat: "score",
  runway_years: "years",
};

/** Whether `metric` printed a bare count of years, for the caller to word. */
export const inYears = (key: string) => UNITS[key] === "years";

export function metric(key: string, value: number | null | undefined, lang: string) {
  if (!isNum(value)) return null;
  switch (UNITS[key]) {
    case "pct":
      return percent(value, { lang });
    case "score":
      return Math.round(value).toString();
    case "years":
      return formatter(lang, { maximumFractionDigits: 1 }).format(value);
    default:
      return `${value.toFixed(1)}x`;
  }
}

/** "9 Oct 2026" — an API calendar day in the reader's locale; junk comes back as is. */
export function longDay(iso: string, lang: string): string {
  const date = parseDay(iso);
  if (!date) return iso;
  return new Intl.DateTimeFormat(lang, {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

export function score(value: number | null | undefined): string | null {
  return isNum(value) ? Math.round(value).toString() : null;
}

/** The colour a verdict reads in: action to take, or nothing to do. */
export function verdictTone(verdict: Verdict): Tone {
  switch (verdict) {
    case "sell":
    case "pass":
      return "down";
    case "trim":
    case "watch":
    case "bet":
      return "warn";
    case "add":
    case "buy":
      return "up";
    default:
      return "flat";
  }
}

/** The verdicts that ask the reader to do something. */
export const ACTIONS: Verdict[] = ["sell", "trim", "add"];

/** `?add=` as a list, upper-cased, de-duplicated, empties dropped. */
export function parseAdded(raw: string | null): string[] {
  const out: string[] = [];
  for (const part of (raw ?? "").split(",")) {
    const symbol = part.trim().toUpperCase();
    if (symbol && !out.includes(symbol)) out.push(symbol);
  }
  return out;
}

/** What the server accepts in `add`, checked before asking it. */
export const SYMBOL = /^[A-Z0-9][A-Z0-9.\-=^]{0,19}$/;
export const MAX_ADDED = 10;

/** A held name's gain or loss: "+152 € (6,7 %)", the money alone without a
 * cost, the share alone without a price; null when neither is known. */
export function pnl(
  row: { pnl: number | null; pnl_pct: number | null },
  base: string,
  lang: string,
): string | null {
  const amount = money(row.pnl, { currency: base, lang, signed: true });
  const share = percent(row.pnl_pct, { lang });
  if (amount && share) return `${amount} (${share})`;
  return amount ?? share;
}

/** The gain as a DS chip, green up, red down; null when nothing is known. */
export function pnlChip(
  row: { pnl: number | null; pnl_pct: number | null },
  base: string,
  lang: string,
): ChipSpec | null {
  const text = pnl(row, base, lang);
  return text ? { text, tone: toneOf(row.pnl ?? row.pnl_pct) } : null;
}

/**
 * Whether a read that left names loading on the server is worth asking for
 * again: once per question (`asked` = base and added tickers), never in a loop.
 */
export function askAgain(read: Review, retried: string | null, asked: string): boolean {
  return (read.pending ?? 0) > 0 && retried !== asked;
}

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

/** One entry checklist line as the reader wrote it: "fwd P/E ≤ 30×". */
export function entryText(
  line: EntryCheck,
  t: (key: string, values?: Record<string, string | number>) => string,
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
  fit: { set: boolean; lines: EntryCheck[] },
  t: (key: string, values?: Record<string, string | number>) => string,
  lang: string,
):
  | {
      rule: string;
      level: number;
      text: string;
      shown: string | null;
      state: EntryCheck["state"];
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

/** A figure in a checklist line's own unit: "2.5%" for a yield, "30×" for a P/E. */
export function entryFigure(rule: string, value: number, lang: string): string {
  const digits = Number.isInteger(value) ? 0 : 1;
  return ENTRY_PCT.has(rule)
    ? percent(value, { lang, digits, points: true })
    : `${decimal(value, { lang, digits })}×`;
}
