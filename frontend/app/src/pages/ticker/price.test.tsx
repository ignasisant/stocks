/**
 * The price row answers a holder in order: the price and why it moved, where
 * it sits, what it does to the holding — every figure of the holding priced
 * at the number on the price tile and printed in the reader's own money.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { calendarDay } from "../../shell/dates";
import { layout } from "./layout";
import { HoldingStrip, PriceSection, intraday } from "./Price";
import type { JournalEntry } from "../../ui/Journal";
import type { AssetKind } from "../../shell/assets";
import type {
  Bars,
  EarningsEvent,
  Quote,
  TickerPosition,
  Trend,
  Valuation,
} from "./types";
import { DASH, money, percent } from "../../shell/format";
import { setNumberLang } from "../../shell/numbers";

// The English strings the row is read through, slots filled as the real
// hook fills them; every other key renders as itself, as with no catalog.
vi.mock("../../shell/i18n", async (original) => ({
  ...(await original<typeof import("../../shell/i18n")>()),
  useT: () => (key: string, slots?: Record<string, string | number>) => {
    const catalog: Record<string, string> = {
      "ticker.position_value": "Position value",
      "ticker.unrealised_pl": "Unsold gain",
      "ticker.n_shares": "{n} shares",
      "ticker.hover_surprise": "surprise",
      "ticker.off_high": "{pct} off the high",
      "ticker.at_high": "at the high",
      "ticker.pe_vs_avg": "{pct} vs {rng} avg",
      "ticker.in_days": "in {n} days",
      "ticker.results_recent": "**Results {date}**  EPS {eps} vs {est} est.",
      "ticker.results_recent_bare": "**Results {date}**  EPS {eps}",
      "ticker.today_chip": "{amt} today",
      "ticker.since_close": "day move since the {date} close",
      "ticker.avg_cost_note": "avg buy {avg}",
      "ticker.trend": "Trend",
      "ticker.trend_up": "Uptrend",
      "ticker.trend_down": "Downtrend",
      "ticker.trend_mixed": "Mixed",
      "ticker.trend_momentum": "12-1 {pct}",
      "ticker.trend_vs": "{pct} vs {index}",
      "ticker.trend_short": "short history",
    };
    let value = catalog[key] ?? key;
    for (const [name, slot] of Object.entries(slots ?? {})) {
      value = value.replaceAll(`{${name}}`, String(slot));
    }
    return value;
  },
}));

// A phone's column, switched on per test: the hero rather than the metric row.
const column = vi.hoisted(() => ({ phone: false }));
// The shell's hook, so the card's fold (ui/Fold) folds with it.
vi.mock("../../shell/useMobile", () => ({ useMobile: () => column.phone }));

// The chart's palette reads CSS tokens off the document; with none, each is "".
const dom = () => {
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "" }));
  vi.stubGlobal("document", { documentElement: {}, querySelector: () => null });
};
afterEach(() => vi.unstubAllGlobals());

function isoDay(offset: number): string {
  const day = new Date();
  day.setDate(day.getDate() + offset);
  const month = String(day.getMonth() + 1).padStart(2, "0");
  return `${day.getFullYear()}-${month}-${String(day.getDate()).padStart(2, "0")}`;
}

/** `days` daily closes ending today, rising from `from` to `to`. */
function bars(days: number, from: number, to: number): Bars {
  const dates = Array.from({ length: days }, (_, i) => isoDay(i - days + 1));
  const close = dates.map((_, i) => from + ((to - from) * i) / (days - 1));
  return {
    ticker: "ORCL",
    range: "1y",
    interval: "1d",
    dates,
    series: { Close: close, SMA20: close, SMA50: close, SMA200: close, RSI14: close },
    dividends: dates.map(() => null),
    rangebreaks: [],
  };
}

// Pre-market after a miss: the quote is the honest price, the last bar is
// last night's close, and the row must not mix the two.
const quote: Quote = {
  ticker: "ORCL",
  price: 676.88,
  pct: -0.0296,
  session: "pre",
  as_of: isoDay(0),
  market_open: false,
  currency: "USD",
  price_base: 602.52,
  fx_rate: 0.8902,
  fx_as_of: isoDay(0),
  base: "EUR",
  high_52w: 760,
  low_52w: 550,
};

const position: TickerPosition = {
  ticker: "ORCL",
  held: true,
  shares: 8.8861,
  currency: "USD",
  cost_native: 5462.6,
  avg_cost_native: 614.78,
  base: "EUR",
  value: 5517.35,
  weight: 0.038,
  cost_base: 4782.09,
  trades: [],
  brokers: {},
  custody: [],
};

const events: EarningsEvent[] = [
  {
    date: isoDay(-1),
    eps_estimate: 5.46,
    reported_eps: 3.83,
    surprise_pct: -29.9,
    beat: false,
  },
  {
    date: isoDay(90),
    eps_estimate: 5.6,
    reported_eps: null,
    surprise_pct: null,
    beat: null,
  },
];

const valuation: Valuation = {
  ticker: "ORCL",
  source: "edgar",
  basis: "ttm",
  current: 31.4,
  current_verdict: "expensive",
  current_tone: "orange",
  dates: [],
  pe: [],
  recurring_current: null,
  recurring_pe: [],
  windows: [
    {
      window: "1y",
      days: 365,
      mean: 30,
      recurring_mean: null,
      median: 30,
      low: 20,
      high: 40,
      percentile: 55,
      premium: 0.05,
    },
    {
      window: "5y",
      days: 1825,
      mean: 28,
      recurring_mean: null,
      median: 27,
      low: 15,
      high: 45,
      percentile: 85,
      premium: 0.12,
    },
  ],
};

const render = (
  held: TickerPosition | null,
  own: Quote | null = quote,
  history: Bars = bars(260, 560, 697.52),
) =>
  renderToStaticMarkup(
    <PriceSection
      query={{ state: "loaded", data: history, reload: () => {} }}
      quote={own}
      events={events}
      position={held}
      range="1y"
      offered={null}
      onRange={() => {}}
      candles={false}
      onCandles={() => {}}
      shape={layout("stock")}
      valuation={valuation}
    />,
  );

describe("the price row for a holder", () => {
  it("values the holding at the price on the tile, in the reader's money", () => {
    dom();
    const html = render(position);
    // 8.8861 shares at the pre-market 676.88, restated through the quote's
    // own rate: never the 697.52 close the last bar still carries.
    const valueBase = 8.8861 * 676.88 * (602.52 / 676.88);
    expect(html).toContain(`€${money(valueBase, { digits: 2 }) ?? DASH}`);
    expect(html).not.toContain(money(8.8861 * 697.52, { digits: 2 }) ?? DASH);
    // The native figure stays as the note, and the day's move in euros rides
    // the tile as a chip, greyed because the session has not opened.
    expect(html).toContain(
      money(8.8861 * 676.88, { currency: "USD", digits: 2 }) ?? DASH,
    );
    const today = valueBase - valueBase / (1 - 0.0296);
    expect(html).toContain(`-€${money(Math.abs(today), { digits: 2 }) ?? DASH} today`);
    expect(html).toContain("ag-chip-flat");
    // The gain is value less the basis in euros at each trade's rate — the
    // Portfolio page's figure — with its percentage beside it.
    const gain = valueBase - 4782.09;
    expect(html).toContain(`+€${money(gain, { digits: 2 }) ?? DASH}`);
    expect(html).toContain(
      percent(gain / 4782.09, { digits: 2, signed: "always", tight: true }) ?? DASH,
    );
    expect(html).toContain("avg buy $614.78");
    expect(html).toContain("3.8%");
    expect(html).toContain("8.8861 shares");
    // A holder reads euros on the value tile: no "≈ €" under the price.
    expect(html).not.toContain("≈ €");
  });

  it("frames the price in the year, the P/E in its history, and dates the next report", () => {
    dom();
    const html = render(position);
    expect(html).toContain("550 – 760");
    expect(html).toContain(
      `${percent(676.88 / 760 - 1, { digits: 1, signed: "always", tight: true }) ?? DASH} off the high`,
    );
    expect(html).toContain('class="tk-range"');
    expect(html).toContain("31.4");
    expect(html).toContain("+12% vs 5y avg");
    expect(html).toContain(calendarDay(isoDay(90)));
    expect(html).toContain("in 90 days");
    // RSI is a chart overlay now, not a tile.
    expect(html).not.toContain("RSI (14)");
  });

  it("says why the price moved when a report landed this week", () => {
    dom();
    const html = render(position);
    expect(html).toContain(`Results ${calendarDay(isoDay(-1))}`);
    expect(html).toContain("EPS 3.83 vs 5.46 est.");
    expect(html).toContain("-29.9%");
    expect(html).toContain("surprise");
  });

  it("falls back to the native gain when the base-currency basis is missing", () => {
    dom();
    const html = render({ ...position, cost_base: null });
    const gainNative = 8.8861 * 676.88 - 5462.6;
    expect(html).toContain(
      money(gainNative, { currency: "USD", digits: 2, signed: "always" }) ?? DASH,
    );
  });
});

describe("the price row for a reader who does not hold the name", () => {
  it("keeps the price in their money and the year's frame, and no holding", () => {
    dom();
    const html = render(null);
    expect(html).toContain("≈ €602.52");
    expect(html).toContain("550 – 760");
    expect(html).not.toContain("Position value");
    expect(html).not.toContain("Unsold gain");
  });

  it("puts the currency's mark where the reader's language does", () => {
    dom();
    setNumberLang("es");
    try {
      // Spanish writes the euro after the figure: never "€602,52".
      const html = render(null);
      expect(html).toMatch(/≈ 602,52\s€/u);
      expect(html).not.toContain("€602");
      expect(render({ ...position, cost_base: null })).toContain(
        money(8.8861 * 676.88, { currency: "USD", digits: 2 }) ?? DASH,
      );
    } finally {
      setNumberLang("en");
    }
  });

  it("still marks the buys and sells of a position since closed", () => {
    dom();
    const closed: TickerPosition = {
      ticker: "ORCL",
      held: false,
      shares: null,
      currency: null,
      cost_native: null,
      avg_cost_native: null,
      base: null,
      value: null,
      weight: null,
      trades: [
        { date: isoDay(-200), action: "buy", price: 580, quantity: 4 },
        { date: isoDay(-30), action: "sell", price: 680, quantity: 4 },
      ],
      brokers: {},
      custody: [],
    };
    const html = render(closed);
    expect(html).not.toContain("Position value");
    expect(html).toContain("ticker.my_buys");
    expect(html).toContain("ticker.my_sells");
  });

  it("reads the year off the bars when the quote has none", () => {
    dom();
    const html = render(
      null,
      { ...quote, high_52w: null, low_52w: null },
      bars(400, 100, 220),
    );
    // 400 days of bars, but the year is the last 365: the low is not the
    // first close.
    expect(html).not.toContain("100 – 220");
    expect(html).toContain("– 220");
  });

  it("prints a dash with no year anywhere", () => {
    dom();
    const html = render(
      null,
      { ...quote, high_52w: null, low_52w: null },
      bars(120, 100, 220),
    );
    expect(html).not.toContain("off the high");
    expect(html).not.toContain('class="tk-range"');
  });
});

const EMPTY_TREND: Trend = {
  ticker: "SAN.MC",
  state: null,
  price: null,
  sma50: null,
  sma200: null,
  sma200_rising: null,
  pct_vs_sma200: null,
  mom_12_1: null,
  pct_from_high: null,
  high_52w: null,
  low_52w: null,
  rs_6m: null,
  rs_12m: null,
  bench: null,
  bench_name: null,
  rsi14: null,
  atr_pct: null,
  sessions: 0,
};

const UPTREND: Trend = {
  ...EMPTY_TREND,
  state: "up",
  price: 7.5,
  sma50: 7.2,
  sma200: 6.9,
  sma200_rising: true,
  pct_vs_sma200: 0.087,
  mom_12_1: 0.221,
  pct_from_high: -0.042,
  rs_6m: 0.063,
  rs_12m: 0.11,
  bench: "^IBEX",
  bench_name: "IBEX 35",
  sessions: 500,
};

const withTrend = (trend: Trend | null, kind: AssetKind = "stock") =>
  renderToStaticMarkup(
    <PriceSection
      query={{ state: "loaded", data: bars(260, 560, 697.52), reload: () => {} }}
      quote={quote}
      events={events}
      position={null}
      range="1y"
      offered={null}
      onRange={() => {}}
      candles={false}
      onCandles={() => {}}
      shape={layout(kind)}
      valuation={valuation}
      trend={trend}
    />,
  );

describe("the trend cell", () => {
  it("names the side in words and adds the year's momentum and the home index", () => {
    dom();
    const html = withTrend(UPTREND);
    expect(html).toContain("Trend");
    expect(html).toContain("Uptrend");
    expect(html).toContain(
      `12-1 ${percent(0.221, { digits: 0, signed: "always", tight: true }) ?? DASH}`,
    );
    expect(html).toContain(
      `${percent(0.11, { digits: 0, signed: "always", tight: true }) ?? DASH} vs IBEX 35`,
    );
    // The distance from the high is the range cell's, not said twice.
    expect(html).not.toContain(
      percent(-0.042, { digits: 1, signed: "always", tight: true }) ?? DASH,
    );
  });

  it("reads a downtrend and a mixed one", () => {
    dom();
    const down = withTrend({ ...UPTREND, state: "down", mom_12_1: -0.3, rs_12m: -0.2 });
    expect(down).toContain("Downtrend");
    expect(down).toContain(
      `12-1 ${percent(-0.3, { digits: 0, signed: "always", tight: true }) ?? DASH}`,
    );
    expect(withTrend({ ...UPTREND, state: "mixed" })).toContain("Mixed");
  });

  it("colours the note only where the momentum agrees with the side", () => {
    dom();
    const note = (html: string) =>
      html.match(/class="ag-kpi-note[^"]*">12-1/)?.[0] ?? "";
    expect(note(withTrend(UPTREND))).toContain("ag-tone-up");
    // Back above a rising average after a crash: "up" in words, a falling
    // year in figures, and no green on a negative number.
    const rebound = note(withTrend({ ...UPTREND, mom_12_1: -0.24 }));
    expect(rebound).not.toBe("");
    expect(rebound).not.toContain("ag-tone-");
    const falling = withTrend({ ...UPTREND, state: "down", mom_12_1: -0.3 });
    expect(note(falling)).toContain("ag-tone-down");
  });

  it("leaves out the index for a coin, which has none", () => {
    dom();
    const html = withTrend(
      { ...UPTREND, rs_6m: null, rs_12m: null, bench: null, bench_name: null },
      "crypto",
    );
    expect(html).toContain("Uptrend");
    // The note ends at the momentum: no " · … vs" after it.
    expect(html).toContain(
      `12-1 ${percent(0.221, { digits: 0, signed: "always", tight: true }) ?? DASH}<`,
    );
  });

  it("says the history is short rather than guess a side", () => {
    dom();
    const html = withTrend({ ...EMPTY_TREND, price: 7.5, sessions: 120 });
    expect(html).toContain("short history");
    expect(html).not.toContain("Uptrend");
    // No answer yet: a dash, and no note.
    expect(withTrend(null)).not.toContain("short history");
  });

  it("is not drawn for a money-market fund, whose line only climbs", () => {
    dom();
    const html = withTrend(UPTREND, "money_market");
    expect(html).not.toContain("Uptrend");
    expect(html).not.toContain(">Trend<");
  });
});

describe("the phone hero", () => {
  afterEach(() => {
    column.phone = false;
  });

  it("prints the price and its frame in two lines, the year as a meter row", () => {
    dom();
    column.phone = true;
    const html = render(null);
    // The reader's money and the range's move share the line under the price.
    expect(html).toMatch(/class="tk-hero-meta">≈ €602\.52 · <span class="tk-is-/);
    // The year's two ends either side of its meter, then the distance.
    expect(html).toMatch(
      /tk-hero-range-end">550<\/span><span class="tk-range"[^>]*>.*?<\/span><span class="tk-hero-range-end">760</,
    );
    expect(html).toContain("off the high");
  });

  it("folds the next report and the other figures at the card's foot", () => {
    dom();
    column.phone = true;
    const html = render(null);
    expect(html).toMatch(/<details class="ag-fold">/);
    expect(html).toContain("ticker.more_figures");
    // Closed: the lines wait for the reader to open it.
    expect(html).not.toContain("tk-hero-trend");
  });

  it("leaves a holder's tiles to the strip above the tabs", () => {
    dom();
    column.phone = true;
    const html = render(position);
    // The hero keeps the price, the chart's reading and the year's meter; the
    // holding's own figures are `HoldingStrip`'s, so none is printed twice.
    expect(html).toContain("tk-hero-range");
    expect(html).not.toContain("ag-kpis");
    expect(html).not.toContain("≈ €");
  });
});

describe("the holder's strip", () => {
  const strip = (props: Partial<Parameters<typeof HoldingStrip>[0]> = {}) =>
    renderToStaticMarkup(
      <HoldingStrip
        position={position}
        quote={quote}
        units={false}
        mine={null}
        ticker="ORCL"
        {...props}
      />,
    );
  const hit = {
    type: "criterion",
    action: "thesis",
    state: "hit",
    ticker: "ORCL",
    snapshot: { rule: "thesis" },
  } as unknown as JournalEntry;
  const mine = (entries: JournalEntry[]) => ({
    rules: [],
    entries,
    openAlerts: () => {},
    openJournal: () => {},
  });

  it("reads the price, the value, the gain and the weight in one card", () => {
    const html = strip();
    expect(html).toContain("tk-hold-level");
    // The last word of a label is glued to its "?", so read it without the tags.
    const text = html.replace(/<[^>]+>/g, "");
    expect(text).toContain("Position value");
    expect(text).toContain("Unsold gain");
    expect(html).toContain("ticker.pct_portfolio");
    // The day's move is named as pre-market, not passed off as the session's.
    expect(html).toContain("ticker.session_pre");
  });

  it("draws nothing for a name the reader does not hold", () => {
    expect(strip({ position: { ...position, held: false } })).toBe("");
    expect(strip({ position: null })).toBe("");
  });

  it("lifts an exit rule that has been hit into a band of its own", () => {
    expect(strip({ mine: mine([hit]) })).toContain("tk-hold-alert");
    expect(strip({ mine: mine([{ ...hit, state: "open" }]) })).not.toContain(
      "tk-hold-alert",
    );
    expect(strip()).not.toContain("tk-hold-alert");
  });
});

describe("the line/candles toggle", () => {
  /** The bars with an open, high and low beside each close, `wick` either side. */
  const ohlc = (wick: number): Bars => {
    const one = bars(260, 400, 420);
    const close = one.series.Close ?? [];
    return {
      ...one,
      series: {
        ...one.series,
        Open: close,
        High: close.map((c) => (c === null ? null : c + wick)),
        Low: close.map((c) => (c === null ? null : c - wick)),
      },
    };
  };

  it("reads a once-a-day price as having no candles", () => {
    expect(intraday(ohlc(0))).toBe(false);
    expect(intraday(bars(260, 400, 420))).toBe(false);
    expect(intraday(ohlc(1.5))).toBe(true);
  });

  it("is offered on bars that trade through the day, not on a fund's NAV", () => {
    dom();
    const traded = render(null, quote, ohlc(1.5));
    expect(traded).toContain("ticker.chart_candles");
    const nav = render(null, quote, ohlc(0));
    expect(nav).not.toContain("ticker.chart_candles");
  });
});

describe("one price, and what the day's move starts from", () => {
  afterEach(() => {
    column.phone = false;
  });

  it("prints the quote's price in session too, not the chart's last bar", () => {
    dom();
    // In session the last bar used to head the row: a second figure beside
    // the DCF, the targets and the comps, which are all read at the quote.
    const open: Quote = { ...quote, session: null, market_open: true, price: 690.1 };
    const html = render(null, open, bars(260, 560, 697.52));
    expect(html).toContain("690.10 USD");
    expect(html).not.toContain("697.52 USD");
  });

  it("falls back on the last close only when there is no quote", () => {
    dom();
    expect(render(null, null, bars(260, 560, 697.52))).toContain("697.52");
  });

  it("names the close a weekend or holiday move starts from", () => {
    dom();
    column.phone = true;
    // This year's, which the hero prints without it.
    const closed = `${new Date().getFullYear()}-11-21`;
    const old: Quote = {
      ...quote,
      session: null,
      ref_close: closed,
      ref_close_note: true,
    };
    const html = render(null, old);
    const date = calendarDay(closed, undefined, false);
    expect(html).toContain(`day move since the ${date} close`);
  });

  it("says nothing extra on an ordinary day", () => {
    dom();
    column.phone = true;
    const html = render(null, {
      ...quote,
      ref_close: "2026-11-20",
      ref_close_note: false,
    });
    expect(html).not.toContain("since the");
  });

  it("does not name a close for a move the quote did not give", () => {
    dom();
    column.phone = true;
    const html = render(null, {
      ...quote,
      pct: null,
      ref_close: "2026-11-21",
      ref_close_note: true,
    });
    expect(html).not.toContain("since the");
  });
});
