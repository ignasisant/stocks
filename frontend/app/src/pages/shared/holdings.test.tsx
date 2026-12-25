/** What a shared book opens on, and that it offers only what the grant sent. */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { SharedBook } from "../../api.gen";
import { Holdings } from "./Holdings";

const book = (performance: boolean): SharedBook => ({
  grant: "g",
  owner: "ana@example.com",
  facets: { composition: "weights", performance, amounts: false },
  base: "EUR",
  count: 6,
  unpriced: 1,
  performance: null,
  amounts: null,
  positions: (
    [
      ["AAA", 0.05],
      ["BBB", null],
      ["CCC", 0.5],
      ["DDD", 0.1],
      ["EEE", 0.3],
      ["FFF", 0.05],
    ] as const
  ).map(([ticker, weight]) => ({
    ticker,
    weight,
    pnl_pct: performance ? 0.1 : null,
    day_pct: null,
    week_pct: null,
    month_pct: null,
    amounts: null,
  })),
});
const draw = (performance: boolean) =>
  renderToStaticMarkup(<Holdings book={book(performance)} />);

describe("Holdings", () => {
  it("opens heaviest first, the unpriced last", () => {
    const order = [...draw(true).matchAll(/ag-(?:tick|dense)-sym">(\w+)</g)].map(
      (m) => m[1],
    );
    expect(order).toEqual(["CCC", "EEE", "DDD", "AAA", "FFF", "BBB"]);
  });

  it("offers returns to filter and sort by only when they are shared", () => {
    expect(draw(true)).toContain("circle.result_down");
    expect(draw(true)).toContain("circle.col_total");
    expect(draw(false)).not.toContain("circle.result_down");
    expect(draw(false)).not.toContain("circle.col_total");
  });
});
