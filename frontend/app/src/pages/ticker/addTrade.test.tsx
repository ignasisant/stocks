import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { EditPlan } from "../../api.gen";
import { amount } from "../../shell/numbers";
import {
  type Draft,
  TradeForm,
  TradePlan,
  count,
  localDay,
  majorUnit,
  recentDays,
  sellLimit,
  tradeRow,
} from "./AddTrade";

const draft = (over: Partial<Draft> = {}): Draft => ({
  side: "buy",
  date: "2026-11-18",
  quantity: "16,16135",
  price: "309,4",
  fee: "",
  currency: "EUR",
  ...over,
});

describe("majorUnit", () => {
  it("turns a pence quote into pounds", () => {
    expect(majorUnit("GBp", 1234)).toEqual({ currency: "GBP", price: 12.34 });
  });
  it("keeps a major currency as it is", () => {
    expect(majorUnit("EUR", 422.62)).toEqual({ currency: "EUR", price: 422.62 });
    expect(majorUnit("GBP", 12)).toEqual({ currency: "GBP", price: 12 });
  });
  it("has no currency when the quote had none", () => {
    expect(majorUnit(null, 5)).toEqual({ currency: null, price: 5 });
  });
});

describe("amount", () => {
  it("reads a comma or a point as the decimal mark", () => {
    expect(amount("26,51")).toBe(26.51);
    expect(amount("26.51")).toBe(26.51);
  });
  it("is NaN for anything that is not a number", () => {
    expect(amount("")).toBeNaN();
    expect(amount("1,2,3")).toBeNaN();
    expect(amount("abc")).toBeNaN();
  });
});

describe("tradeRow", () => {
  const today = "2026-11-19";

  it("builds the add row the ledger takes", () => {
    expect(tradeRow("0P00006SZ0.F", draft({ fee: "1,5" }), today)).toEqual({
      date: "2026-11-18",
      ticker: "0P00006SZ0.F",
      action: "buy",
      quantity: 16.16135,
      price: 309.4,
      currency: "EUR",
      fee: 1.5,
      note: "",
    });
  });

  it("reads an empty fee as zero", () => {
    expect(tradeRow("X", draft(), today)?.fee).toBe(0);
  });

  it("refuses what the ledger would refuse", () => {
    expect(tradeRow("X", draft({ quantity: "0" }), today)).toBeNull();
    expect(tradeRow("X", draft({ quantity: "" }), today)).toBeNull();
    expect(tradeRow("X", draft({ price: "" }), today)).toBeNull();
    expect(tradeRow("X", draft({ currency: "EU" }), today)).toBeNull();
    expect(tradeRow("X", draft({ date: "" }), today)).toBeNull();
  });

  it("refuses a day after today", () => {
    expect(tradeRow("X", draft({ date: "2026-11-20" }), today)).toBeNull();
    expect(tradeRow("X", draft({ date: today }), today)).not.toBeNull();
  });
});

describe("count and localDay", () => {
  it("keeps the decimals a count has, six at most", () => {
    expect(count(16.16135)).toMatch(/16[.,]16135/);
    expect(count(22)).toBe("22");
    expect(count(0.123456789)).toMatch(/0[.,]123457/);
  });
  it("is the local calendar day", () => {
    expect(localDay(new Date(2026, 0, 5, 23, 30))).toBe("2026-01-05");
  });
});

describe("TradeForm", () => {
  const form = (over: Partial<Draft> = {}, ready = true) =>
    renderToStaticMarkup(
      <TradeForm
        draft={draft(over)}
        today="2026-11-19"
        ready={ready}
        onDraft={() => undefined}
        onReview={() => undefined}
        onCancel={() => undefined}
      />,
    );

  it("shows the total so an amount typed as a price stands out", () => {
    expect(form()).toContain("ticker.trade_total");
  });

  it("caps the date at today and disables review until the row is valid", () => {
    expect(form()).toContain('max="2026-11-19"');
    expect(form({}, false)).toMatch(/<button type="submit"[^>]*disabled/);
  });
});

describe("TradePlan", () => {
  const plan = (ok: boolean): EditPlan => ({
    ops: [],
    changes: [],
    effects: [
      {
        ticker: "X",
        currency: "EUR",
        held_before: 0,
        held_after: 10,
        cost_before: 0,
        cost_after: 100,
        realized_before: {},
        realized_after: {},
      },
    ],
    positions_before: 0,
    positions_after: 1,
    problems: ok ? [] : ["sells 10 X but only 0 are held"],
    token: "t",
    ok,
  });

  const draw = (ok: boolean) =>
    renderToStaticMarkup(
      <TradePlan
        plan={plan(ok)}
        busy={false}
        onConfirm={() => undefined}
        onBack={() => undefined}
      />,
    );

  it("refuses a price its day never traded near: says why, offers only back", () => {
    const html = renderToStaticMarkup(
      <TradePlan
        plan={plan(true)}
        off="BYD never traded near $70,004.68"
        busy={false}
        onConfirm={() => undefined}
        onBack={() => undefined}
      />,
    );
    expect(html).toMatch(/role="alert"[^>]*>BYD never traded near/);
    expect(html).not.toContain("ticker.trade_confirm");
    expect(html).not.toContain("ticker.trade_help");
    expect(html).toContain("ticker.trade_back");
    expect(draw(true)).not.toContain('role="alert"');
  });

  it("offers confirm only for a plan that can go ahead", () => {
    expect(draw(true)).toContain("ticker.trade_confirm");
    expect(draw(false)).not.toContain("ticker.trade_confirm");
    expect(draw(false)).toContain("only 0 are held");
  });
});

describe("the day's close", () => {
  const form = (over: Partial<Parameters<typeof TradeForm>[0]> = {}) =>
    renderToStaticMarkup(
      <TradeForm
        draft={draft()}
        today="2026-11-19"
        ready
        onDraft={() => {}}
        onReview={() => {}}
        onCancel={() => {}}
        {...over}
      />,
    );

  it("offers today and the two weekdays before it, past the weekend", () => {
    expect(recentDays("2026-12-31")).toEqual([
      "2026-12-31",
      "2026-12-30",
      "2026-12-29",
    ]);
    // A Monday, then a Sunday.
    expect(recentDays("2026-12-28")).toEqual([
      "2026-12-28",
      "2026-12-25",
      "2026-12-24",
    ]);
    expect(recentDays("2026-12-27")).toEqual([
      "2026-12-27",
      "2026-12-25",
      "2026-12-24",
    ]);
  });

  it("marks the day the draft stands on", () => {
    expect(form().match(/tk-trade-day" aria-pressed="true"/g)).toHaveLength(1);
    expect(form({ draft: draft({ date: "2026-01-05" }) })).not.toContain(
      'tk-trade-day" aria-pressed="true"',
    );
  });

  it("offers the close beside a price the reader typed, and says when it is in", () => {
    const known = { state: "known", price: 311 } as const;
    expect(form({ dayPrice: known })).toContain("tk-trade-use");
    expect(form({ dayPrice: known, draft: draft({ price: "311" }) })).not.toContain(
      "tk-trade-use",
    );
    expect(form()).not.toContain("tk-trade-use");
  });
});

describe("sellLimit", () => {
  const sale = (quantity: string, date = "2026-11-18") =>
    draft({ side: "sell", quantity, date });

  it("refuses more than is held today", () => {
    expect(sellLimit(sale("10,5"), 10, "2026-11-18")?.over).toBe(true);
    expect(sellLimit(sale("1"), 0, "2026-11-18")?.over).toBe(true);
  });
  it("takes all of it, float dust included", () => {
    expect(sellLimit(sale("0,3"), 0.1 + 0.2, "2026-11-18")?.over).toBe(false);
  });
  it("leaves an earlier day to the plan", () => {
    expect(sellLimit(sale("99", "2026-11-02"), 10, "2026-11-18")).toEqual({
      held: 10,
      now: false,
      over: false,
    });
  });
  it("says nothing of a buy, or of a holding not read yet", () => {
    expect(sellLimit(draft(), 10, "2026-11-18")).toBeNull();
    expect(sellLimit(sale("99"), null, "2026-11-18")).toBeNull();
  });
});

describe("TradeForm on a sale", () => {
  const form = (quantity: string, held: number | null) =>
    renderToStaticMarkup(
      <TradeForm
        draft={draft({ side: "sell", quantity })}
        defaults={{ currency: "EUR", price: 300, held }}
        today="2026-11-18"
        ready
        onDraft={() => {}}
        onReview={() => {}}
        onCancel={() => {}}
      />,
    );

  it("says what is held and offers parts of it", () => {
    const html = form("", 40);
    expect(html).toContain("ticker.trade_have");
    expect(html).toContain("ticker.trade_all");
  });
  it("marks an oversell and holds the review back", () => {
    const html = form("41", 40);
    expect(html).toContain("ticker.trade_over");
    expect(html).toContain('aria-invalid="true"');
    expect(html).toMatch(/type="submit"[^>]*disabled/);
  });
  it("locks nothing while the holding is unknown", () => {
    const html = form("41", null);
    expect(html).not.toContain("tk-trade-held");
    expect(html).not.toMatch(/type="submit"[^>]*disabled/);
  });
});
