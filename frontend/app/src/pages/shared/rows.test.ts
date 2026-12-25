import { describe, expect, it } from "vitest";
import type { Profile } from "../../shell/tickers";
import type { SharedPosition } from "../../api.gen";
import { filterRows, rowsOf, sectorsOf, topWeight, weightOf } from "./rows";

const PROFILES: Record<string, Partial<Profile>> = {
  NVDA: { name: "NVIDIA", sector: "Technology" },
  XOM: { name: "Exxon Mobil", sector: "Energy" },
  IE00B5BMR087: { symbol: "CSPX.L", name: "iShares S&P 500", is_fund: true },
  "CSPX.L": { symbol: "CSPX.L", name: "iShares S&P 500", is_fund: true },
  "BTC-EUR": { name: "Bitcoin", is_crypto: true },
};
const known = (ticker: string) =>
  PROFILES[ticker]
    ? ({ ticker, name: "", logo: null, ...PROFILES[ticker] } as Profile)
    : null;

const at = (ticker: string, weight: number | null, pnl_pct: number | null) =>
  ({ ticker, weight, pnl_pct }) as SharedPosition;

const rows = rowsOf(
  [
    at("XOM", 0.1, -0.2),
    at("NVDA", 0.4, 0.9),
    at("IE00B5BMR087", 0.3, 0),
    at("BTC-EUR", 0.2, 0.1),
    at("ZZZ", null, null),
  ],
  ["CSPX.L", "AAPL"],
  known,
);
const NAMES: Record<string, string> = { energy: "Energía" };
const names = (key: string) => NAMES[key] ?? key;
const ALL = { needle: "", result: "all", sector: "", mine: false } as const;
const tickers = (filters: Partial<Parameters<typeof filterRows>[1]>) =>
  filterRows(rows, { ...ALL, ...filters }, names).map((row) => row.ticker);

describe("a shared book's rows", () => {
  it("are found by symbol, company or sector in the reader's words", () => {
    expect(tickers({ needle: "nvd" })).toEqual(["NVDA"]);
    expect(tickers({ needle: "exxon" })).toEqual(["XOM"]);
    expect(tickers({ needle: "energia" })).toEqual(["XOM"]);
    expect(tickers({ needle: "cspx" })).toEqual(["IE00B5BMR087"]);
    expect(tickers({ needle: "nothing" })).toEqual([]);
  });

  it("split by result, a flat or unpriced one in neither half", () => {
    expect(tickers({ result: "up" })).toEqual(["NVDA", "BTC-EUR"]);
    expect(tickers({ result: "down" })).toEqual(["XOM"]);
    expect(tickers({})).toHaveLength(5);
  });

  it("meet the reader's own book on the resolved symbol", () => {
    expect(tickers({ mine: true })).toEqual(["IE00B5BMR087"]);
  });

  it("filters add up", () => {
    expect(tickers({ result: "up", sector: "crypto" })).toEqual(["BTC-EUR"]);
    expect(tickers({ result: "down", sector: "crypto" })).toEqual([]);
  });

  it("group by sector, heaviest first and the unclassified last", () => {
    expect(sectorsOf(rows).map((s) => s.key)).toEqual([
      "technology",
      "funds",
      "crypto",
      "energy",
      "unknown",
    ]);
  });

  it("weigh what is shown, and say nothing when nothing is priced", () => {
    expect(weightOf(rows)).toBeCloseTo(1);
    expect(topWeight(rows, 2)).toBeCloseTo(0.7);
    expect(weightOf([{ weight: null }])).toBeNull();
  });
});
