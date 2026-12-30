import { describe, expect, it } from "vitest";

import type { TaxSale } from "./api";
import { moneyIn } from "../../shell/format";
import { perShare, salesByPosition, salesByTicker } from "./Tax";
import { noteSlots } from "./taxWords";

const sale = (ticker: string, gain: number): TaxSale => ({
  ticker,
  buy_date: "2025-01-02",
  sell_date: "2025-06-02",
  quantity: 1,
  cost: 100,
  proceeds: 100 + gain,
  gain,
  matched: "fifo",
  term: null,
});

describe("salesByTicker", () => {
  it("adds each name's sales up, the largest result either way first", () => {
    const names = salesByTicker([
      sale("AAPL", 300),
      sale("TSLA", -900),
      sale("AAPL", 200),
      sale("MSFT", 50),
    ]);
    expect(names).toEqual([
      { ticker: "TSLA", count: 1, gain: -900 },
      { ticker: "AAPL", count: 2, gain: 500 },
      { ticker: "MSFT", count: 1, gain: 50 },
    ]);
  });
});

describe("salesByPosition", () => {
  it("folds each name's sales into one row with sums and date spans", () => {
    const rows = salesByPosition([
      { ...sale("SEZL", 300), buy_date: "2025-03-28", sell_date: "2026-06-10" },
      sale("ACMR", 100),
      { ...sale("SEZL", -50), buy_date: "2025-11-13", sell_date: "2026-05-07" },
    ]);
    expect(rows).toEqual([
      {
        ticker: "SEZL",
        sales: 2,
        first_buy: "2025-03-28",
        last_buy: "2025-11-13",
        first_sell: "2026-05-07",
        last_sell: "2026-06-10",
        quantity: 2,
        cost: 200,
        proceeds: 450,
        gain: 250,
      },
      {
        ticker: "ACMR",
        sales: 1,
        first_buy: "2025-01-02",
        last_buy: "2025-01-02",
        first_sell: "2025-06-02",
        last_sell: "2025-06-02",
        quantity: 1,
        cost: 100,
        proceeds: 200,
        gain: 100,
      },
    ]);
  });
});

describe("perShare", () => {
  it("divides cost and proceeds by the shares sold", () => {
    const each = perShare({
      ...sale("CLSK", 79),
      quantity: 75,
      cost: 718,
      proceeds: 797,
    });
    expect(each.buy).toBeCloseTo(9.5733, 4);
    expect(each.sell).toBeCloseTo(10.6267, 4);
  });

  it("has no sale price for a write-off", () => {
    expect(perShare({ ...sale("CLSK", -100), proceeds: 0 })).toEqual({
      buy: 100,
      sell: null,
    });
  });

  it("has no prices for a sale of no shares", () => {
    expect(perShare({ ...sale("CLSK", 12), quantity: 0, cost: 0 })).toEqual({
      buy: null,
      sell: null,
    });
  });
});

describe("noteSlots", () => {
  const plain = (slots: Record<string, string>) =>
    Object.fromEntries(
      Object.entries(slots).map(([k, v]) => [k, v.replace(/\u00a0/g, " ")]),
    );
  const note = {
    key: "brought_note",
    kwargs: { year: "2025", rate: "9.5" },
    amounts: { brought: 12920, costs: 3.5 },
  };

  it("writes money, not the year, the reader's way", () => {
    expect(plain(noteSlots(note, moneyIn("es", "EUR"), "es"))).toEqual({
      year: "2025",
      rate: "9,5",
      brought: "12.920 €",
      costs: "3,50 €",
    });
    expect(plain(noteSlots(note, moneyIn("en", "EUR"), "en")).brought).toBe("€12,920");
  });

  it("writes a four-digit amount as the figures beside it do", () => {
    const money = moneyIn("es", "EUR");
    const slots = noteSlots(
      { key: "x", kwargs: {}, amounts: { a: 2920 } },
      money,
      "es",
    );
    expect(slots.a).toBe(money(2920));
    expect(plain(slots).a).toBe("2.920 €");
  });

  it("reads an answer kept from before amounts existed", () => {
    expect(
      noteSlots({ key: "x", kwargs: { used: "5" } }, moneyIn("en", "EUR"), "en"),
    ).toEqual({ used: "5" });
  });
});
