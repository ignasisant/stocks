import { describe, expect, it } from "vitest";
import type { Ask, Issue, Preview, Row } from "./api";
import {
  confirmed,
  doubtsOf,
  dropped,
  formerTickers,
  merged,
  misread,
  opened,
  coinOf,
  positionsOf,
  repriced,
  reread,
  rowsOf,
  spanOf,
  without,
} from "./doubts";

const issue = (key: string, params: Record<string, string | number> = {}): Issue => ({
  severity: key === "validate.price_doubt" ? "warning" : "error",
  field: "price",
  key,
  params,
  message: key,
});

const row = (ticker: string, extra: Partial<Row> = {}): Row => ({
  date: "2025-03-03",
  ticker,
  action: "buy",
  quantity: 3,
  price: 100,
  currency: "USD",
  fee: 0,
  note: "",
  issues: [],
  duplicate: false,
  ...extra,
});

const batch = (extra: Partial<Preview> = {}): Preview => ({
  platform: "revolut",
  label: "Revolut",
  kind: "trades",
  unavailable: false,
  filename: "a.csv",
  digest: "d",
  importable: [],
  rejected: [],
  duplicates: 0,
  skipped: [],
  broker: "revolut",
  needs_broker: false,
  ...extra,
});

const odd = (fixed?: number) =>
  row("AAPL", {
    price: 2344,
    cash: 7032,
    gain: 0.4,
    issues: [
      issue("validate.price_doubt", {
        price: "2344",
        close: "234.10",
        ...(fixed ? { fixed } : {}),
      }),
    ],
  });
const short = (ticker: string, held: string, date = "2025-04-01") =>
  row(ticker, {
    action: "sell",
    quantity: 5,
    date,
    issues: [issue("validate.oversell", { quantity: "5", held, date })],
  });

describe("doubtsOf", () => {
  it("has nothing to ask of a clean statement", () => {
    expect(doubtsOf(opened(batch({ importable: [row("AAPL")] })))).toEqual([]);
  });

  it("asks once a company for the purchase its sales are missing", () => {
    const review = opened(
      batch({
        rejected: [
          short("NVDA", "0.0000", "2025-05-01"),
          short("NVDA", "2.0000"),
          short("MSFT", "1.0000", "2025-06-01"),
        ],
      }),
    );
    expect(doubtsOf(review)).toMatchObject([
      { kind: "sold", ticker: "NVDA", selling: 10, held: 2 },
      { kind: "sold", ticker: "MSFT", selling: 5, held: 1 },
    ]);
  });

  it("asks about a price until it is confirmed or put right", () => {
    const review = opened(batch({ importable: [odd(234.4)] }));
    const [doubt] = doubtsOf(review);
    expect(doubt).toMatchObject({ kind: "price", close: 234.1, fixed: 234.4 });
    expect(doubtsOf(confirmed(review, review.batch.importable[0]!))).toEqual([]);
    const right = repriced(review, review.batch.importable[0]!, 234.4);
    expect(doubtsOf(right)).toEqual([]);
    expect(right.batch.importable[0]).toMatchObject({ price: 234.4, gain: null });
    expect(right.batch.importable[0]!.cash).toBeCloseTo(703.2);
  });

  it("says nothing of the price of a row the book already holds", () => {
    const review = opened(batch({ importable: [{ ...odd(), duplicate: true }] }));
    expect(doubtsOf(review)).toEqual([]);
    expect(doubtsOf({ ...review, keep: true })).toHaveLength(1);
  });

  it("lists many refused rows on one screen", () => {
    const refused = Array.from({ length: 6 }, (_, i) =>
      row(`T${i}`, { issues: [issue("validate.bad_price")] }),
    );
    expect(doubtsOf(opened(batch({ rejected: refused.slice(0, 5) })))).toHaveLength(5);
    expect(doubtsOf(opened(batch({ rejected: refused })))).toMatchObject([
      { kind: "refusals" },
    ]);
  });

  it("asks for the broker last, and not of an empty lot", () => {
    const some = opened(batch({ needs_broker: true, importable: [odd()] }));
    expect(doubtsOf(some).map((d) => d.kind)).toEqual(["price", "broker"]);
    expect(doubtsOf({ ...some, broker: "ing" })).toHaveLength(1);
    expect(doubtsOf(opened(batch({ needs_broker: true })))).toEqual([]);
  });
});

describe("the lot as it changes", () => {
  it("leaves refused rows out and remembers them", () => {
    const refused = row("X", { issues: [issue("validate.bad_price")] });
    const next = dropped(opened(batch({ rejected: [refused] })), [refused]);
    expect(rowsOf(next.batch)).toEqual([]);
    expect(next.out).toEqual([refused]);
  });

  it("takes out one of two rows that say the same", () => {
    expect(without([row("A"), row("A")], row("A"))).toHaveLength(1);
    expect(without([row("A")], row("B"))).toHaveLength(1);
  });

  it("keeps what only the file could say over a second reading", () => {
    const before = batch({ label: "Revolut", doubted: ["AMT", "GONE"] });
    before.importable = [
      row("AMT", {
        issues: [{ ...issue("validate.ticker_doubt"), severity: "warning" }],
      }),
    ];
    const after = batch({ label: "", importable: [row("AMT", { price: 5 })] });
    const now = merged(before, after);
    expect(now).toMatchObject({ label: "Revolut", doubted: ["AMT"] });
    expect(now.importable[0]!.issues).toHaveLength(1);
  });

  it("keeps a total that was off until its own rows are corrected", () => {
    const before = batch({
      importable: [row("ADA-EUR"), row("DOT-EUR")],
      settled: false,
      unsettled: ["ADA-EUR", "DOT-EUR"],
      earlier: ["DOT-EUR"],
    });
    const one = batch({
      importable: [row("ADA-EUR", { quantity: 9 }), row("DOT-EUR")],
    });
    expect(merged(before, one)).toMatchObject({
      settled: false,
      unsettled: ["DOT-EUR"],
      earlier: ["DOT-EUR"],
    });
    const both = batch({ importable: [row("ADA-EUR", { quantity: 9 })] });
    expect(merged(before, both)).toMatchObject({ settled: null, unsettled: [] });
  });
});

describe("coinOf", () => {
  it("names the coin of a pair, and nothing for a share", () => {
    expect(coinOf("BTC-EUR")).toBe("BTC");
    expect(coinOf("BRK-B")).toBe("");
    expect(coinOf("SAN.MC")).toBe("");
  });
});

describe("positionsOf", () => {
  it("counts what is left of each company and what it cost", () => {
    const [nvda] = positionsOf([
      row("NVDA", { quantity: 10, price: 100, date: "2025-01-01" }),
      row("NVDA", { action: "split", quantity: 2, price: 0, date: "2025-02-01" }),
      row("NVDA", { action: "sell", quantity: 5, price: 80, date: "2025-03-01" }),
    ]);
    expect(nvda).toMatchObject({ held: 15, average: 50 });
  });

  it("does not claim a count the rows alone cannot make", () => {
    const rows = [row("AAPL"), row("BAD", { action: "merger_in" })];
    const said = positionsOf(rows, new Set(["AAPL"]));
    expect(said.map((p) => p.held)).toEqual([null, null]);
  });

  it("reads a fraction's rounding as all sold", () => {
    const [p] = positionsOf([
      row("A", { quantity: 0.1 + 0.2, date: "2025-01-01" }),
      row("A", { quantity: 0.3, action: "sell", date: "2025-02-01" }),
    ]);
    expect(p).toMatchObject({ held: 0, average: null });
  });
});

it("spans the first day to the last", () => {
  expect(spanOf([])).toBeNull();
  expect(
    spanOf([row("A", { date: "2025-02-01" }), row("A", { date: "2024-01-05" })]),
  ).toEqual({ from: "2024-01-05", to: "2025-02-01" });
});

describe("formerTickers", () => {
  it("groups the rows the book has under another ticker, one entry a company", () => {
    const told = issue("validate.renamed_duplicate", { known: "OLDX" });
    const needed = issue("validate.renamed_needed", { known: "OLDY" });
    const found = formerTickers([
      row("NEWX", { issues: [told] }),
      row("OTHR", { issues: [issue("validate.duplicate")] }),
      row("NEWX", { issues: [told], action: "sell" }),
      row("NEWY", { issues: [needed] }),
    ]);
    expect(found.map((c) => [c.ticker, c.known, c.needed, c.rows.length])).toEqual([
      ["NEWX", "OLDX", false, 2],
      ["NEWY", "OLDY", true, 1],
    ]);
  });
});

describe("a word only the reader can explain", () => {
  const ask = (word: string): Ask => ({
    word,
    rows: 2,
    options: ["in", "out", "ignore"],
    date: "2025-04-25",
    asset: "MSFT",
    quantity: 5,
  });
  const recipe = { route: "columns" };
  const asked = opened(
    batch({
      asks: [ask("Canje"), ask("Abono")],
      doubted: ["AAPL"],
      importable: [row("AAPL")],
      recipe,
    }),
  );

  it("is asked before anything its answer could change", () => {
    expect(doubtsOf(asked).map((d) => d.kind)).toEqual(["word", "word", "tickers"]);
  });

  it("is not asked again once the reader could not say", () => {
    const next = { ...asked, unknown: ["Canje"] };
    expect(doubtsOf(next)[0]).toMatchObject({ kind: "word", ask: { word: "Abono" } });
    // Nor by the reading another answer gives.
    const again = reread(next, batch({ asks: [ask("Canje")] }), { Abono: "in" });
    expect(doubtsOf(again)).toEqual([]);
    expect(again.said).toEqual({ Abono: "in" });
  });

  it("keeps the reading through a recheck, and drops it with a row put right", () => {
    expect(merged(asked.batch, batch()).recipe).toEqual(recipe);
    expect(misread(asked).batch.recipe).toEqual({ ...recipe, wrong: true });
    expect(misread(opened(batch())).batch.recipe).toBeUndefined();
    const lot = opened(batch({ importable: [odd(23.44)], recipe }));
    expect(repriced(lot, lot.batch.importable[0]!, 23.44).batch.recipe).toEqual({
      ...recipe,
      wrong: true,
    });
    expect(confirmed(lot, lot.batch.importable[0]!).batch.recipe).toEqual(recipe);
  });

  it("asks what shares that came in had cost, and only of the model's rows", () => {
    const came = row("MSFT", {
      action: "transfer_in",
      price: 0,
      issues: [issue("validate.no_cost")],
    });
    const lot = { importable: [came, row("AAPL")] };
    expect(doubtsOf(opened(batch({ ...lot, platform: "llm" })))).toMatchObject([
      { kind: "cost", row: { ticker: "MSFT" } },
    ]);
    expect(doubtsOf(opened(batch(lot)))).toEqual([]);
  });
});
