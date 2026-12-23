/**
 * The price chart on a phone: drawn at the width it has, its y labels inside
 * the plot, and a legend whose entries switch series off.
 *
 * Rendered to static markup with no catalog loaded, so copy comes out as its
 * key.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import {
  labeller,
  moveBetween,
  PriceChart,
  spanLength,
  stretch,
  zoomable,
} from "./PriceChart";
import { Legend, Tooltip, frame } from "./plot";
import type { Bars } from "./types";

// `chart()` reads the page's custom properties: with none, every one is "".
beforeAll(() => {
  vi.stubGlobal("document", { documentElement: {} });
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "" }));
});
afterAll(() => vi.unstubAllGlobals());

const dates = Array.from({ length: 60 }, (_, i) => {
  const day = new Date(Date.UTC(2026, 0, 1 + i));
  return day.toISOString().slice(0, 10);
});
const close = dates.map((_, i) => 100 + i);
const sma = (offset: number) => close.map((value) => value + offset);

const bars = {
  ticker: "AAA",
  range: "6mo",
  interval: "1d",
  dates,
  series: {
    Close: close,
    Open: close,
    High: close,
    Low: close,
    SMA20: sma(-2),
    SMA50: sma(-4),
    SMA200: sma(-6),
  },
  dividends: dates.map(() => null),
} as unknown as Bars;

const render = (mobile: boolean) =>
  renderToStaticMarkup(
    <PriceChart
      bars={bars}
      events={[]}
      trades={[]}
      avgCost={null}
      candles={false}
      mobile={mobile}
      t={(key) => key}
    />,
  );

describe("PriceChart", () => {
  it("sets the y labels inside the plot on a phone, in a gutter on a desktop", () => {
    expect(render(true)).toContain("tk-grid tk-grid-in");
    expect(render(false)).not.toContain("tk-grid-in");
  });

  it("marks where the window began with a dashed rule, its value in the desktop gutter", () => {
    const rule = (html: string) =>
      html.match(/<g class="tk-open">(.*?)<\/g>/)?.[1] ?? "";
    // Starts at 100, which is a gridline: the gutter already prints it.
    expect(rule(render(false))).toContain("ticker.range_start");
    expect(rule(render(false))).not.toContain("<text");
    // Starts between gridlines: the rule says its own value.
    const off = {
      ...bars,
      series: { ...bars.series, Close: close.map((v) => v + 9) },
    } as Bars;
    const html = renderToStaticMarkup(
      <PriceChart
        bars={off}
        events={[]}
        trades={[]}
        avgCost={null}
        candles={false}
        mobile={false}
        t={(key) => key}
      />,
    );
    expect(rule(html)).toContain("<text");
    expect(rule(html)).toContain(">109<");
    // A phone has no gutter to put it in.
    expect(rule(render(true))).not.toContain("<text");
    expect(rule(render(true))).toContain("<line");
  });

  it("draws three date labels on a phone and more on a desktop", () => {
    const labels = (html: string) =>
      (html.match(/<g class="tk-xlabels">(.*?)<\/g>/)?.[1] ?? "").split("<text")
        .length - 1;
    expect(labels(render(true))).toBe(3);
    expect(labels(render(false))).toBeGreaterThan(3);
  });

  it("starts with the 200-day average off on a phone only", () => {
    const phone = render(true);
    const desk = render(false);
    expect(phone).toMatch(/aria-pressed="false"[^>]*>(?:(?!<\/button>).)*SMA200/);
    expect(desk).toMatch(/aria-pressed="true"[^>]*>(?:(?!<\/button>).)*SMA200/);
  });

  // The RSI's 0–100 rides in its own strip under the price, only for a kind
  // that is read by it, and only once it has a value in the window.
  const withRsi = (rsi: boolean, series: (number | null)[]) =>
    renderToStaticMarkup(
      <PriceChart
        bars={{ ...bars, series: { ...bars.series, RSI14: series } }}
        events={[]}
        trades={[]}
        avgCost={null}
        candles={false}
        rsi={rsi}
        mobile={false}
        t={(key) => key}
      />,
    );

  it("draws the RSI strip under the price, with its levels and a legend entry", () => {
    const html = withRsi(
      true,
      dates.map((_, i) => (i < 14 ? null : 40 + i)),
    );
    expect(html).toContain('class="tk-svg tk-rsi"');
    expect(html).toMatch(
      /aria-pressed="true"[^>]*>(?:(?!<\/button>).)*ticker\.rsi_label/,
    );
    expect(html).toContain(">70<");
    expect(html).toContain(">30<");
    // The window's last value is 99, past 70: coloured and spelled out.
    expect(html).toContain("ticker.rsi_overbought");
  });

  it("draws no RSI for a kind not read by it, nor before it has a value", () => {
    const series = dates.map((_, i) => 50 + (i % 5));
    expect(withRsi(false, series)).not.toContain("tk-rsi");
    expect(withRsi(false, series)).not.toContain("ticker.rsi_label");
    expect(
      withRsi(
        true,
        dates.map(() => null),
      ),
    ).not.toContain("tk-rsi");
  });
});

describe("labeller", () => {
  it("carries the day over several intraday sessions, the clock alone on one", () => {
    const stamp = "2026-05-07 15:30";
    expect(labeller("en-GB", true, false, true)(stamp)).toBe("Thu 7, 15:30");
    expect(labeller("es", true, false, true)(stamp)).toBe("jue 7, 15:30");
    expect(labeller("en-GB", true)(stamp)).toBe("15:30");
  });
});

describe("moveBetween", () => {
  it("reads the change between the first and last priced bars", () => {
    expect(moveBetween([100, 110, 125], 0, 2)).toEqual({
      a: 0,
      z: 2,
      start: 100,
      end: 125,
      pct: 25,
    });
  });

  it("skips gaps at either end instead of anchoring on them", () => {
    const move = moveBetween([null, 50, null, 40, null], 0, 4);
    expect(move).toMatchObject({ a: 1, z: 3, start: 50, end: 40 });
    expect(move?.pct).toBeCloseTo(-20);
  });

  it("says nothing with one priced bar or a zero start", () => {
    expect(moveBetween([null, 50, null], 0, 2)).toBeNull();
    expect(moveBetween([0, 50], 0, 1)).toBeNull();
  });
});

describe("stretch", () => {
  it("orders a drag that ran right to left", () => {
    expect(stretch({ from: 9, to: 4 })).toEqual({ a: 4, b: 9 });
  });

  it("is nothing while the press has not moved off its bar", () => {
    expect(stretch({ from: 4, to: 4 })).toBeNull();
    expect(stretch(null)).toBeNull();
  });
});

describe("spanLength", () => {
  const t = (key: string, values?: Record<string, string | number>) =>
    values ? `${key} ${JSON.stringify(values)}` : key;

  it("counts sessions on a daily chart, singular for one", () => {
    expect(spanLength(dates, "1d", 0, 80, t)).toBe('ticker.span_sessions_n {"n":80}');
    expect(spanLength(dates, "1d", 3, 4, t)).toBe("ticker.span_sessions_one");
  });

  it("counts weeks and months on the coarser max chart", () => {
    expect(spanLength(dates, "1wk", 0, 12, t)).toBe('ticker.span_weeks_n {"n":12}');
    expect(spanLength(dates, "1mo", 0, 1, t)).toBe("ticker.span_months_one");
  });

  it("reads market time inside one intraday session", () => {
    const day = ["2026-05-18 09:30", "2026-05-18 09:35", "2026-05-18 09:40"];
    const many = Array.from({ length: 81 }, (_, i) => `2026-05-18 ${i}`);
    expect(spanLength(day, "5m", 0, 2, t)).toBe('ticker.span_minutes {"m":10}');
    expect(spanLength(many, "5m", 0, 80, t)).toBe('ticker.span_hours {"h":6,"m":"40"}');
  });

  it("counts sessions once intraday ends fall on different days", () => {
    const week = [
      "2026-05-18 15:30",
      "2026-05-19 09:30",
      "2026-05-19 15:30",
      "2026-05-20 09:30",
    ];
    expect(spanLength(week, "30m", 0, 3, t)).toBe('ticker.span_sessions_n {"n":2}');
  });
});

describe("zoomable", () => {
  it("takes three bars or more, and calls anything shorter a mis-click", () => {
    expect(zoomable({ a: 4, b: 7 })).toBe(true);
    expect(zoomable({ a: 4, b: 6 })).toBe(false);
    expect(zoomable(null)).toBe(false);
  });
});

describe("PriceChart measuring hint", () => {
  it("words the gesture for touch and for a mouse", () => {
    const html = render(false);
    expect(html).toContain("ticker.span_hint_touch");
    expect(html).toContain("ticker.span_hint_mouse");
  });
});

describe("Tooltip", () => {
  const box = frame({ width: 320, height: 260 });
  const lines = [{ text: "Price 100" }];

  it("marks a reading that carries a fill or an event so the strip can grow", () => {
    const rich = renderToStaticMarkup(
      <Tooltip frame={box} x={10} title="d" lines={lines} more />,
    );
    const plain = renderToStaticMarkup(
      <Tooltip frame={box} x={10} title="d" lines={lines} />,
    );
    expect(rich).toContain("tk-tip-more");
    expect(plain).not.toContain("tk-tip-more");
  });

  it("floats beside the pointer when given a place, below or above it", () => {
    const below = renderToStaticMarkup(
      <Tooltip
        frame={box}
        x={10}
        title="d"
        lines={lines}
        float={{ top: "calc(44px + 100px)", up: false }}
      />,
    );
    const above = renderToStaticMarkup(
      <Tooltip
        frame={box}
        x={10}
        title="d"
        lines={lines}
        float={{ top: "calc(44px + 200px)", up: true }}
      />,
    );
    expect(below).toContain("tk-tip-float");
    expect(below).not.toContain("tk-tip-more");
    expect(below).toContain("top:calc(44px + 100px)");
    expect(below).not.toContain("ag-tip-up");
    expect(above).toContain("ag-tip-up");
  });
});

describe("Legend", () => {
  const items = [
    { label: "Price", color: "red" },
    { label: "SMA20", color: "blue", key: "SMA20" },
  ];

  it("is a plain list without a toggle", () => {
    const html = renderToStaticMarkup(<Legend items={items} />);
    expect(html).not.toContain("<button");
  });

  it("makes keyed items buttons that say whether they are on", () => {
    const html = renderToStaticMarkup(
      <Legend items={items} onToggle={() => {}} hidden={new Set(["SMA20"])} />,
    );
    expect(html).toContain('aria-pressed="false"');
    expect(html).toContain("tk-legend-off");
    expect(html.match(/<button/g)).toHaveLength(1);
  });
});
