/**
 * Finding one's way in somebody else's book: which rows a search and the
 * filters keep, and what the kept ones add up to. Kept away from the markup
 * so a test can hold it.
 *
 * Everything here reads what the grant already sent plus the public profile
 * of each ticker (name, sector); nothing asks the server for more of the book.
 */

import type { SharedPosition } from "../../api.gen";
import type { Profile } from "../../shell/tickers";
import { findRows } from "../../shell/find";
import { sectorKey } from "../../shell/sectors";

export type Result = "all" | "up" | "down";
export const RESULTS = ["all", "up", "down"] as const;

/** A position with what is publicly known of its ticker. */
export type Row = SharedPosition & {
  symbol: string;
  name: string;
  /** A `sentiment.sector_*` key: a sector, `funds`, `crypto` or `unknown`. */
  sector: string;
  /** The reader holds it too. */
  mine: boolean;
};

type Known = (ticker: string) => Profile | null;

const symbolOf = (ticker: string, known: Known) =>
  (known(ticker)?.symbol || ticker).toUpperCase();

function sectorOf(profile: Profile | null): string {
  if (profile?.is_crypto) return "crypto";
  if (profile?.is_fund) return "funds";
  return profile?.sector ? sectorKey(profile.sector) : "unknown";
}

/** `held` is the reader's own tickers; the two books may name one share
 * differently (an ISIN, a symbol), so they meet on the resolved symbol. */
export function rowsOf(
  positions: SharedPosition[],
  held: string[],
  known: Known,
): Row[] {
  const mine = new Set(held.map((ticker) => symbolOf(ticker, known)));
  return positions.map((p) => {
    const profile = known(p.ticker);
    const symbol = symbolOf(p.ticker, known);
    return {
      ...p,
      symbol,
      name: profile?.name ?? "",
      sector: sectorOf(profile),
      mine: mine.has(symbol),
    };
  });
}

export type Filters = {
  needle: string;
  result: Result;
  /** Empty for every sector. */
  sector: string;
  mine: boolean;
};

/** The rows the filters leave. `sectorName` puts a sector key in the reader's
 * words, so typing "energía" finds the oil companies. */
export function filterRows(
  rows: Row[],
  { needle, result, sector, mine }: Filters,
  sectorName: (key: string) => string,
): Row[] {
  const kept = rows.filter(
    (row) =>
      (result === "all" ||
        (result === "up" ? (row.pnl_pct ?? 0) > 0 : (row.pnl_pct ?? 0) < 0)) &&
      (!sector || row.sector === sector) &&
      (!mine || row.mine),
  );
  return findRows(kept, needle, (row) => [row.name, sectorName(row.sector)]);
}

/** Summed weight, or null when no row carries one (none is priced yet). */
export function weightOf(rows: Pick<SharedPosition, "weight">[]): number | null {
  const weights = rows.flatMap((row) => (row.weight == null ? [] : [row.weight]));
  return weights.length ? weights.reduce((sum, one) => sum + one, 0) : null;
}

/** How much of the book its `n` biggest positions are. */
export function topWeight(
  rows: Pick<SharedPosition, "weight">[],
  n: number,
): number | null {
  return weightOf(
    [...rows].sort((a, b) => (b.weight ?? 0) - (a.weight ?? 0)).slice(0, n),
  );
}

export type SectorShare = { key: string; count: number; weight: number | null };

/** The book's sectors, heaviest first; the unclassified rows close the list. */
export function sectorsOf(rows: Row[]): SectorShare[] {
  const groups = new Map<string, Row[]>();
  for (const row of rows) {
    groups.set(row.sector, [...(groups.get(row.sector) ?? []), row]);
  }
  const last = (key: string) => (key === "unknown" ? 1 : 0);
  return [...groups]
    .map(([key, list]) => ({ key, count: list.length, weight: weightOf(list) }))
    .sort(
      (a, b) =>
        last(a.key) - last(b.key) ||
        (b.weight ?? 0) - (a.weight ?? 0) ||
        a.key.localeCompare(b.key),
    );
}
