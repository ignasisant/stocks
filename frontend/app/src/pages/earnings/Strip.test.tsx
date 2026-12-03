/**
 * The next-seven-days strip, the month in the address, the legend's counts and
 * the buy-back band: the pure parts, and the markup they draw.
 *
 * Rendered to static markup with no catalog loaded, so copy comes out as its
 * key.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  kindCounts,
  monthKey,
  monthsFrom,
  parseMonth,
  recent,
  weighed,
  weightOf,
  within,
} from "./data";
import type {
  CalendarEvent,
  CalendarResult,
  EarningsCalendar,
  RepurchaseWindow,
} from "./data";
import MonthGrid, { dotKinds } from "./MonthGrid";
import { Strip } from "./Strip";

const print = (ticker: string, date: string, days_until: number): CalendarEvent =>
  ({ ticker, date, days_until }) as CalendarEvent;

describe("the month in the address", () => {
  it("reads a valid month and nothing else", () => {
    expect(parseMonth("2026-12")).toEqual([2026, 12]);
    expect(parseMonth("2026-13")).toBeNull();
    expect(parseMonth("2026-1")).toBeNull();
    expect(parseMonth(null)).toBeNull();
  });

  it("counts months from today's, behind and ahead, across a year", () => {
    expect(monthsFrom("2026-11-16", 2026, 11)).toBe(0);
    expect(monthsFrom("2026-11-16", 2027, 2)).toBe(3);
    expect(monthsFrom("2026-11-16", 2026, 8)).toBe(-3);
    expect(monthKey(2026, 3)).toBe("2026-03");
  });
});

describe("the weights", () => {
  const weights = { AAPL: 0.12, MSFT: 0.08 };

  it("is null for a name with no weight, never zero", () => {
    expect(weightOf(weights, "AAPL")).toBe(0.12);
    expect(weightOf(weights, "NVDA")).toBeNull();
    expect(weightOf(undefined, "AAPL")).toBeNull();
  });

  it("sums only what is known, and says nothing when nothing is", () => {
    const events = [print("AAPL", "2026-11-17", 1), print("NVDA", "2026-11-18", 2)];
    expect(weighed(events, weights)).toBeCloseTo(0.12);
    expect(weighed([print("NVDA", "2026-11-18", 2)], weights)).toBeNull();
  });

  it("looks seven days ahead, today included, and not behind", () => {
    expect(within(0)).toBe(true);
    expect(within(7)).toBe(true);
    expect(within(8)).toBe(false);
    expect(within(-1)).toBe(false);
    expect(within(null)).toBe(false);
  });
});

describe("the strip", () => {
  const draw = (events: CalendarEvent[], weights?: Record<string, number>) =>
    renderToStaticMarkup(
      <Strip
        events={events}
        dividends={[]}
        deadlines={[]}
        windows={[]}
        banks={[]}
        weights={weights}
        onPick={() => {}}
      />,
    );

  it("lists what lands inside the week with the share of the book it carries", () => {
    const html = draw(
      [print("AAPL", "2026-11-17", 1), print("MSFT", "2026-11-18", 2)],
      { AAPL: 0.12, MSFT: 0.08 },
    );
    expect(html).toContain("earnings.strip_prints");
    expect(html).toContain("earnings.strip_weight");
    expect(html.match(/earnings\.strip_weighs/g)).toHaveLength(2);
    expect(html).toContain("AAPL");
  });

  it("leaves a print beyond the week out, and says so when nothing is left", () => {
    const html = draw([print("AAPL", "2026-12-20", 34)]);
    expect(html).toContain("earnings.strip_none");
    expect(html).not.toContain("earn-strip-list");
  });

  it("still lists the names when no weight is known", () => {
    const html = draw([print("AAPL", "2026-11-17", 1)]);
    expect(html).toContain("earn-strip-list");
    expect(html).not.toContain("earnings.strip_weigh");
  });
});

const printed = (
  ticker: string,
  date: string,
  beat: boolean | null,
  surprise_pct: number | null = beat === null ? null : beat ? 5 : -5,
): CalendarResult =>
  ({
    ticker,
    date,
    eps_estimate: 1,
    reported_eps: 1,
    surprise_pct,
    beat,
  }) as CalendarResult;

/** The ISO day `days` from `now` on the local clock, as the page builds it. */
const dayFrom = (now: Date, days: number) => {
  const at = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
  return `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}-${String(at.getDate()).padStart(2, "0")}`;
};

describe("the latest reports", () => {
  const now = new Date(2026, 11, 3, 9);

  it("keeps the month behind today, newest first, and not today", () => {
    const kept = recent(
      [
        printed("OLD", "2026-11-02", true),
        printed("EDGE", "2026-11-03", true),
        printed("CRM", "2026-12-02", true),
        printed("DSGX", "2026-12-01", false),
        printed("TODAY", "2026-12-03", true),
      ],
      now,
    );
    expect(kept.map((result) => result.ticker)).toEqual(["CRM", "DSGX", "EDGE"]);
  });

  it("shows five at most, the newest", () => {
    const many = [20, 21, 22, 23, 24, 25, 26].map((day) =>
      printed(`T${day}`, `2026-11-${day}`, true),
    );
    expect(recent(many, now).map((result) => result.ticker)).toEqual([
      "T26",
      "T25",
      "T24",
      "T23",
      "T22",
    ]);
  });

  it("crosses a month and a year", () => {
    const january = new Date(2027, 0, 3, 9);
    const kept = recent([printed("AAPL", "2026-12-10", true)], january);
    expect(kept).toHaveLength(1);
  });

  const draw = (results: CalendarResult[] | undefined) =>
    renderToStaticMarkup(
      <Strip
        events={[]}
        dividends={[]}
        deadlines={[]}
        windows={[]}
        banks={[]}
        results={results}
        weights={{ CRM: 0.02 }}
        onPick={() => {}}
      />,
    );

  it("draws a beat and a miss with their verdict, surprise and weight", () => {
    const today = new Date();
    const html = draw([
      printed("CRM", dayFrom(today, -1), true, 19.2),
      printed("DSGX", dayFrom(today, -2), false, -15.4),
    ]);
    expect(html).toContain("earnings.strip_past_title");
    expect(html).toContain('class="beat"');
    expect(html).toContain('class="miss"');
    expect(html).toContain("earnings.key_beat");
    expect(html).toContain("earnings.key_miss");
    expect(html).toContain("earn-up");
    expect(html).toContain("earn-down");
    expect(html.match(/earnings\.strip_weighs/g)).toHaveLength(1);
  });

  it("never calls a print with nothing to compare a miss", () => {
    const html = draw([printed("NEW", dayFrom(new Date(), -1), null)]);
    expect(html).toContain('class="printed"');
    expect(html).not.toContain("earnings.key_miss");
    expect(html).not.toContain("earn-down");
  });

  it("has no block when nothing printed in the month, or no results were passed", () => {
    expect(draw([printed("OLD", dayFrom(new Date(), -45), true)])).not.toContain(
      "earnings.strip_past_title",
    );
    expect(draw(undefined)).not.toContain("earnings.strip_past_title");
  });
});

describe("the legend's counts", () => {
  const data = {
    upcoming: [print("AAPL", "2026-11-17", 1), print("NVDA", "2026-11-18", 2)],
    results: [{ ticker: "AAPL", date: "2026-10-30" }],
    dividends: [],
    tax_deadlines: [{ key: "a" }],
    repurchase_windows: [{ ticker: "AAPL" }],
    central_banks: [{ bank: "fed" }],
    groups: {},
  } as unknown as EarningsCalendar;

  it("counts every date a pill holds", () => {
    expect(kindCounts(data, null)).toMatchObject({
      earnings: 3,
      tax: 2,
      banks: 1,
      trades: 0,
      dividends: 0,
      markets: 0,
    });
  });

  it("cuts the name-bound kinds by the group, and leaves the reader's own", () => {
    expect(kindCounts(data, new Set(["AAPL"]))).toMatchObject({ earnings: 2, tax: 2 });
  });
});

describe("the grid", () => {
  const window: RepurchaseWindow = {
    ticker: "AAPL",
    sell_date: "2026-10-12",
    date: "2026-10-14",
    days_until: 0,
    loss: 100,
    currency: "USD",
    window: "2m",
  };

  const grid = (windows: RepurchaseWindow[]) =>
    renderToStaticMarkup(
      <MonthGrid
        year={2026}
        month={10}
        now="2026-10-02"
        events={[]}
        results={[]}
        deadlines={[]}
        windows={windows}
        banks={[]}
        dividends={[]}
        onPick={() => {}}
      />,
    );

  it("draws the buy-back window as one band over the days it runs", () => {
    const html = grid([window]);
    // Sold on the 12th, free on the 14th: the 12th and 13th carry the band.
    expect(html.match(/class="earn-band/g)).toHaveLength(2);
    expect(html).toContain('class="earn-band start"');
    expect(html).toContain('class="earn-band end"');
  });

  it("dims the days already gone and marks nothing on a window-free month", () => {
    const html = grid([]);
    expect(html).toContain("earn-day past");
    expect(html).not.toContain("earn-band");
  });

  it("gives a day a dot per kind, once each, for the phone", () => {
    const day = {
      events: [print("AAPL", "2026-10-28", 26), print("MSFT", "2026-10-28", 26)],
      results: [],
      deadlines: [],
      windows: [],
      banks: [],
      dividends: [],
    };
    expect(dotKinds(day)).toEqual(["print"]);
  });
});
