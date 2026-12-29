/**
 * What the Portfolio charts must keep saying.
 *
 * Things a hand-drawn chart has to do on purpose, each easy to lose in a
 * refactor without any screen going blank: a value axis with round labels, the
 * history tooltip's P/L as an amount and a percentage, the value line coloured
 * by the sign of that P/L, and the correlation grid's −1…+1 colour scale.
 *
 * `token()` reads computed styles off the document, which a node test does not
 * have — stubbed to "no token set", which is all a markup assertion needs.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";

import type { TaxPeriod } from "./api";
import { waterfallBars } from "./Attribution";
import {
  AxisLabel,
  BookAndRates,
  BookHistory,
  Donut,
  Heatmap,
  PeriodBars,
  Waterfall,
  type WaterfallBar,
  ReturnLines,
  bookRatesTip,
  bookSpanTip,
  bookTip,
  correlationBand,
  correlationStats,
  foldSlices,
  lineMoney,
  dateTicks,
  sliceTip,
  type SliceDetail,
} from "./charts";

beforeAll(() => {
  vi.stubGlobal("document", { documentElement: {} });
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "" }));
});

describe("BookHistory", () => {
  const points = Array.from({ length: 10 }, (_, i) => ({
    date: `2026-01-${String(i + 1).padStart(2, "0")}`,
    injected: 1000,
    value: 1000 + i * 10,
    pnl_pct: (i * 10) / 1000,
  }));

  const labels = {
    injected: "Injected",
    value: "Value",
    profit: "Profit",
    loss: "Loss",
    pnl: "P/L",
  };
  const money = (v: number, signed?: boolean) => `${signed && v > 0 ? "+" : ""}€${v}`;
  const pct = (v: number) => `${(v * 100).toFixed(1)}%`;

  it("carries the P/L amount and percentage in its tooltip", () => {
    const rows = bookTip(points[9]!, labels, money, pct);
    expect(rows.map((row) => `${row.label} ${row.value}`)).toEqual([
      "Profit €1090",
      "Injected €1000",
      "P/L +€90 (9.0%)",
    ]);
    // Under water, the value is named as the loss series is.
    expect(bookTip({ value: 900, injected: 1000 }, labels, money, pct)[0]?.label).toBe(
      "Loss",
    );
  });

  it("splits a span's change into money put in and what the market did", () => {
    const rows = bookSpanTip(
      { value: 1000, injected: 1000 },
      { value: 1600, injected: 1500 },
      labels,
      money,
    );
    expect(rows.map((row) => `${row.label} ${row.value}`)).toEqual([
      "Value +€600",
      "Injected +€500",
      "P/L +€100",
    ]);
  });

  it("draws the value line in two colours across a crossover", () => {
    const crossing = [1000, 1010, 990, 980].map((value, i) => ({
      date: `2026-02-0${i + 1}`,
      injected: 1000,
      value,
    }));
    const out = renderToStaticMarkup(
      <BookHistory
        points={crossing}
        labels={labels}
        money={money}
        percent={pct}
        formatDate={(iso) => iso}
      />,
    );
    // Injected (dashed) plus one value run per sign.
    expect(out.match(/<polyline/g)).toHaveLength(3);
    // Both legend entries, since this window draws both colours.
    expect(out).toContain("Profit");
    expect(out).toContain("Loss");
  });

  it("lets a far-off injected line leave the axis instead of filling under it", () => {
    // A month of a book well in profit: value moves 100, sits 2000 above.
    const month = [3000, 3050, 3020, 3100].map((value, i) => ({
      date: `2026-03-0${i + 1}`,
      injected: 1000,
      value,
    }));
    const out = renderToStaticMarkup(
      <BookHistory
        points={month}
        labels={labels}
        money={money}
        percent={pct}
        formatDate={(iso) => iso}
      />,
    );
    // No band and no dashed line: only the value line.
    expect(out).not.toContain("<path");
    expect(out.match(/<polyline/g)).toHaveLength(1);
    // The axis fits the value, not the gap down to injected.
    expect(out).not.toMatch(/text-anchor="end"[^>]*>€1000</);
    // Injected's amount is still on screen, pinned with the way to it.
    expect(out).toContain("Injected €1000 ↓");
  });

  it("renders its axis and legend", () => {
    const out = renderToStaticMarkup(
      <BookHistory
        points={points}
        labels={{
          injected: "Injected",
          value: "Value",
          profit: "Profit",
          loss: "Loss",
          pnl: "P/L",
        }}
        money={(v, signed) => `${signed && v > 0 ? "+" : ""}€${v}`}
        percent={(v) => `${(v * 100).toFixed(1)}%`}
        formatDate={(iso) => iso}
      />,
    );
    // A value axis: at least one money label in the gutter.
    expect(out).toMatch(/text-anchor="end"[^>]*>€1/);
  });
});

describe("BookAndRates", () => {
  const points = [1000, 1100, 950, 1200].map((value, i) => ({
    date: `2026-0${i + 1}-28`,
    value,
    invested: 1000,
  }));
  const render = (rate: (number | null)[]) =>
    renderToStaticMarkup(
      <BookAndRates
        points={points}
        series={[
          { label: "Your money", points: rate },
          { label: "Your picks", points: [0, 0.1, -0.05, 0.2], dashed: true },
        ]}
        labels={{
          invested: "Injected",
          value: "Value",
          profit: "Profit",
          loss: "Loss",
          gain: "Gain",
        }}
        money={(v) => `€${v}`}
        format={(v) => `${(v * 100).toFixed(0)}%`}
        formatDate={(iso) => iso}
      />,
    );

  it("draws the money and the rates under one legend", () => {
    const out = render([0, 0.1, -0.05, 0.2]);
    for (const label of ["Injected", "Profit", "Loss", "Your money", "Your picks"]) {
      expect(out).toContain(label);
    }
    // The money floor has its own gutter, and the rates' floor its zero line.
    expect(out).toMatch(/text-anchor="end"[^>]*>€1/);
    expect(out).toContain(">0%<");
  });

  it("breaks a rate line where a month has no rate instead of bridging it", () => {
    // Two leading nulls leave one run of two points for the money line.
    const out = render([null, null, -0.05, 0.2]);
    const money = out.match(/<path d="M[^"]*"[^>]*stroke-dasharray/g) ?? [];
    expect(money).toHaveLength(1); // only the dashed picks line is dashed
    expect(out.match(/<path d="M/g)?.length).toBeGreaterThanOrEqual(3);
  });

  it("stands each month's own return as a bar under the lines", () => {
    const out = renderToStaticMarkup(
      <BookAndRates
        points={points}
        series={[{ label: "Your money", points: [null, null, null, null] }]}
        bars={{ label: "That month", points: [0.02, -0.03, null, 0.05] }}
        labels={{
          invested: "Injected",
          value: "Value",
          profit: "Profit",
          loss: "Loss",
          gain: "Gain",
        }}
        money={(v) => `€${v}`}
        format={(v) => `${(v * 100).toFixed(0)}%`}
        formatDate={(iso) => iso}
      />,
    );
    // One bar per month that has a return, none for the one that does not —
    // and the bars draw even while every since-inception rate is still null.
    expect(out.match(/class="pf-rate-bar"/g)).toHaveLength(3);
    expect(out).toContain("That month");
    // The rates' scale holds them: the +5% bar tops out at the floor's inset
    // (money floor 8 + 200, inset 8), not past it.
    expect(out).toMatch(/class="pf-rate-bar"[^>]*y="216"/);
  });

  it("reads the month's own return in the box, between the money and the rates", () => {
    const rows = bookRatesTip(
      1,
      { value: 1100, invested: 1000 },
      {
        labels: { invested: "Injected", profit: "Profit", loss: "Loss", gain: "Gain" },
        money: (v, signed) => `${signed && v > 0 ? "+" : ""}€${v}`,
        format: (v) => `${(v * 100).toFixed(1)}%`,
        series: [{ label: "Your money", points: [null, null], color: "c" }],
        bars: {
          label: "That month",
          points: [0.02, -0.03],
          format: (v) => `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)}%`,
        },
      },
    );
    expect(rows.map((row) => `${row.label} ${row.value}`)).toEqual([
      "Profit €1100",
      "Injected €1000",
      "Gain +€100",
      "That month -3.0%",
      "Your money —",
    ]);
  });

  it("says in the box which reading a rate is, where the series says", () => {
    // The book's first year is its run so far; from the birthday, per year.
    const reading = (index: number) => (index < 1 ? "not annualised" : "annual");
    const tip = (index: number) =>
      bookRatesTip(
        index,
        { value: 1100, invested: 1000 },
        {
          labels: {
            invested: "Injected",
            profit: "Profit",
            loss: "Loss",
            gain: "Gain",
          },
          money: (v) => `€${v}`,
          format: (v) => `${(v * 100).toFixed(1)}%`,
          series: [
            { label: "Your money", points: [0.07, 0.12], color: "c", tipNote: reading },
            { label: "Your picks", points: [0.05, null], color: "d", tipNote: reading },
          ],
        },
      )
        .slice(3)
        .map((row) => `${row.label} ${row.value}`);
    expect(tip(0)).toEqual([
      "Your money 7.0% (not annualised)",
      "Your picks 5.0% (not annualised)",
    ]);
    // A month with no figure stays a bare dash, no note beside nothing.
    expect(tip(1)).toEqual(["Your money 12.0% (annual)", "Your picks —"]);
  });

  it("draws nothing for a single month", () => {
    const out = renderToStaticMarkup(
      <BookAndRates
        points={points.slice(0, 1)}
        series={[]}
        labels={{
          invested: "Injected",
          value: "Value",
          profit: "Profit",
          loss: "Loss",
          gain: "Gain",
        }}
        money={(v) => `€${v}`}
        format={(v) => `${v}`}
        formatDate={(iso) => iso}
      />,
    );
    expect(out).toBe("");
  });
});

describe("PeriodBars", () => {
  it("puts a value axis in the gutter", () => {
    const out = renderToStaticMarkup(
      <PeriodBars
        periods={[
          {
            period: "2024",
            realized_gain: 1200,
            deductible_loss: 300,
            recovered_loss: 0,
            net_taxable: 900,
          } as unknown as TaxPeriod,
        ]}
        labels={{ gains: "Gains", losses: "Losses", recovered: "Rec", net: "Net" }}
        money={(v) => `€${v}`}
      />,
    );
    expect(out).toMatch(/text-anchor="end"[^>]*>€1000</);
    expect(out).toMatch(/text-anchor="end"[^>]*>€0</);
  });

  it("stacks dividends on the gains and keys them only when paid", () => {
    const period = (dividends: number) =>
      ({
        period: "2024",
        realized_gain: 500,
        deductible_loss: 0,
        recovered_loss: 0,
        dividends,
        net_taxable: 500 + dividends,
      }) as unknown as TaxPeriod;
    const draw = (dividends: number) =>
      renderToStaticMarkup(
        <PeriodBars
          periods={[period(dividends)]}
          labels={{
            gains: "Gains",
            dividends: "Dividends",
            losses: "Losses",
            recovered: "Rec",
            net: "Net",
          }}
          money={(v) => `€${v}`}
        />,
      );
    expect(draw(200)).toContain("Dividends");
    expect(draw(0)).not.toContain("Dividends");
  });
});

describe("Heatmap", () => {
  it("draws a single name as a 1×1 grid, as Plotly does", () => {
    const out = renderToStaticMarkup(
      <Heatmap matrix={{ A: { A: 1 } }} format={(v) => v.toFixed(2)} />,
    );
    expect(out.match(/pf-heat-cell/g)).toHaveLength(1);
  });

  it("is a grid a keyboard can walk: one tab stop, labelled cells", () => {
    const out = renderToStaticMarkup(
      <Heatmap
        matrix={{ A: { A: 1, B: 0.2 }, B: { A: 0.2, B: 1 } }}
        format={(v) => v.toFixed(2)}
        describe={(r, c, v) => `${r} × ${c} ${v}`}
      />,
    );
    expect(out).toContain('role="grid"');
    expect(out.match(/role="gridcell"/g)).toHaveLength(4);
    expect(out.match(/tabindex="0"/g)).toHaveLength(1);
    expect(out).toContain('aria-label="A × B 0.2"');
  });

  it("draws the diagonal and an unmeasured pair apart from the ramp", () => {
    const out = renderToStaticMarkup(
      <Heatmap matrix={{ A: { A: 1 }, B: { B: 1 } }} format={(v) => v.toFixed(2)} />,
    );
    expect(out).toContain("pf-heat-self");
    expect(out).toContain("pf-heat-gap");
  });

  it("draws its colour scale from −1 to +1", () => {
    const out = renderToStaticMarkup(
      <Heatmap
        matrix={{ A: { A: 1, B: 0.2 }, B: { A: 0.2, B: 1 } }}
        format={(v) => v.toFixed(2)}
      />,
    );
    expect(out).toContain("pf-heat-legend");
    expect(out).toContain("-1.00");
    expect(out).toContain("1.00");
  });
});

describe("correlationStats", () => {
  const matrix = {
    A: { A: 1, B: 0.9, C: -0.1 },
    B: { A: 0.9, B: 1, C: 0.3 },
    C: { A: -0.1, B: 0.3, C: 1 },
  };

  it("finds the most alike pair and the name least like the rest", () => {
    const stats = correlationStats(matrix);
    expect(stats.closest).toMatchObject({ a: "A", b: "B", value: 0.9 });
    expect(stats.diversifier?.name).toBe("C");
    expect(stats.perName.A?.peer?.name).toBe("B");
    expect(stats.perName.A?.hedge?.name).toBe("C");
    // Equal weights: the plain mean of the three pairs.
    expect(stats.average).toBeCloseTo((0.9 - 0.1 + 0.3) / 3);
  });

  it("weighs each pair by what the book holds of it", () => {
    const stats = correlationStats(matrix, { A: 0.45, B: 0.45, C: 0.1 });
    expect(stats.average).toBeGreaterThan(correlationStats(matrix).average!);
  });

  it("ranks the closest pair by what the book holds of it", () => {
    const big = {
      A: { A: 1, B: 0.8, C: 0.98, D: 0.98 },
      B: { A: 0.8, B: 1, C: 0, D: 0 },
      C: { A: 0.98, B: 0, C: 1, D: 0.99 },
      D: { A: 0.98, B: 0, C: 0.99, D: 1 },
    };
    // C and D are 0.4 % each at 0.99; A and B are the book.
    const stats = correlationStats(big, { A: 0.5, B: 0.49, C: 0.005, D: 0.005 });
    expect(stats.closest).toMatchObject({ a: "A", b: "B" });
    expect(stats.closest?.together).toBeCloseTo(0.99);
  });

  it("reads a value in words", () => {
    expect(correlationBand(0.85)).toBe("very_high");
    expect(correlationBand(0.5)).toBe("high");
    expect(correlationBand(0.25)).toBe("moderate");
    expect(correlationBand(0)).toBe("low");
    expect(correlationBand(-0.4)).toBe("negative");
  });
});

describe("lineMoney", () => {
  it("reads a shared-denominator return as euros, and the gap to the book", () => {
    // 10 000 in; the book is up 20 %, the index 35 %.
    expect(lineMoney(10_000, 0.2, null)).toEqual({
      worth: 12_000,
      gain: 2_000,
      versus: null,
    });
    const index = lineMoney(10_000, 0.35, 0.2);
    expect(index.worth).toBeCloseTo(13_500);
    expect(index.gain).toBeCloseTo(3_500);
    expect(index.versus).toBeCloseTo(1_500);
  });
});

describe("Donut", () => {
  const detail: SliceDetail = {
    money: (v, signed) => `${signed && v > 0 ? "+" : ""}€${v}`,
    change: (v) => `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)}%`,
    labels: {
      value: "Value",
      invested: "Invested",
      result: "P/L",
      positions: "Positions",
      more: (n) => `+${n} more`,
      pin: "Click to pin",
      close: "Close",
    },
  };

  it("reads a slice as money: worth, what went in, and the P/L between", () => {
    const rows = sliceTip(
      {
        label: "Technology",
        weight: 0.4,
        value: 1500,
        cost: 1000,
        holdings: [
          { ticker: "NVDA", value: 1000, cost: 500 },
          { ticker: "MSFT", value: 500, cost: 500 },
        ],
      },
      detail,
    );
    expect(rows.map((row) => `${row.label} ${row.value}`)).toEqual([
      "Value €1500",
      "Invested €1000",
      "P/L +€500 (+50.0%)",
      "Positions 2",
    ]);
  });

  it("says nothing in money for a slice nothing priced", () => {
    expect(sliceTip({ label: "Unknown", weight: 0.1, value: null }, detail)).toEqual(
      [],
    );
  });

  it("folds the tail into one slice, one holding per ticker", () => {
    const folded = foldSlices(
      [
        {
          label: "Energy",
          weight: 0.02,
          value: 200,
          cost: 100,
          holdings: [{ ticker: "SPY", value: 200, cost: 100 }],
        },
        {
          label: "Utilities",
          weight: 0.01,
          value: 150,
          cost: 120,
          holdings: [
            { ticker: "SPY", value: 100, cost: 50 },
            { ticker: "NEE", value: 50, cost: 70 },
          ],
        },
        { label: "Unknown", weight: 0.01, value: null, cost: null },
      ],
      "Others",
    );
    expect(folded.weight).toBeCloseTo(0.04);
    expect(folded.value).toBe(350);
    expect(folded.cost).toBe(220);
    expect(folded.holdings).toEqual([
      { ticker: "SPY", value: 300, cost: 150 },
      { ticker: "NEE", value: 50, cost: 70 },
    ]);
  });

  it("says what the ring adds up to in the hole, and each slice's money on its row", () => {
    const html = renderToStaticMarkup(
      <Donut
        title="Sector"
        otherLabel="Others"
        format={(f) => `${(f * 100).toFixed(1)}%`}
        detail={detail}
        slices={[
          { label: "Health", weight: 0.25, value: 250, cost: 200 },
          { label: "Technology", weight: 0.75, value: 750, cost: 500 },
        ]}
      />,
    );
    // At rest: the total, not the largest slice read as one.
    expect(html).toContain(
      '<span class="pf-donut-center-label">Value</span><strong>€1000</strong>',
    );
    expect(html).toContain('<span class="pf-legend-money">€750</span>');
    expect(html).toContain('<span class="pf-legend-money">€250</span>');
  });

  it("names its largest slice in the hole when there is no money to sum", () => {
    const html = renderToStaticMarkup(
      <Donut
        title="Sector"
        otherLabel="Others"
        format={(f) => `${(f * 100).toFixed(1)}%`}
        slices={[
          { label: "Health", weight: 0.25 },
          { label: "Technology", weight: 0.75 },
        ]}
      />,
    );
    expect(html).toContain(
      '<span class="pf-donut-center-label">Technology</span><strong>75.0%</strong>',
    );
  });

  it("lists the names a folded slice swallowed, largest first", () => {
    const folded = foldSlices(
      [
        { label: "Energy", weight: 0.01 },
        { label: "Utilities", weight: 0.03 },
      ],
      "Others",
    );
    expect(folded.includes).toEqual(["Utilities", "Energy"]);
  });
});

/** Every calendar day from `from` through `to`, as ISO dates. */
const days = (from: string, to: string) => {
  const out: string[] = [];
  const end = new Date(`${to}T00:00:00Z`);
  for (let at = new Date(`${from}T00:00:00Z`); at <= end;) {
    out.push(at.toISOString().slice(0, 10));
    at.setUTCDate(at.getUTCDate() + 1);
  }
  return out;
};

describe("dateTicks", () => {
  const span = days("2022-04-11", "2026-10-02");

  it("labels whole months across a wide plot, not whichever days the ends are", () => {
    const { indices, yearly } = dateTicks(span, 1800);
    expect(yearly).toBe(false);
    expect(indices.every((index) => span[index]!.endsWith("-01"))).toBe(true);
    expect(indices.map((index) => span[index])).toContain("2024-01-01");
  });

  it("falls back to years on a phone", () => {
    const { indices, yearly } = dateTicks(span, 300);
    expect(yearly).toBe(true);
    expect(indices.map((index) => span[index])).toEqual([
      "2023-01-01",
      "2024-01-01",
      "2025-01-01",
      "2026-01-01",
    ]);
  });

  it("keeps start, middle and end for a window inside one month", () => {
    const short = days("2026-09-02", "2026-09-30");
    expect(dateTicks(short, 600).indices).toEqual([0, 14, 28]);
  });
});

describe("ReturnLines", () => {
  const dates = days("2025-01-01", "2025-12-31");
  const ramp = (to: number) => dates.map((_, i) => (to * i) / (dates.length - 1));
  const render = (label?: string) =>
    renderToStaticMarkup(
      <ReturnLines
        dates={dates}
        label={label}
        format={(v) => `${(v * 100).toFixed(1)}%`}
        tickFormat={(v) => `${Math.round(v * 100)}%`}
        formatDate={(iso) => iso.slice(0, 7)}
        legendValues
        series={[
          { label: "Mine", points: ramp(0.3), color: "#fff", focal: true },
          { label: "Basket", points: ramp(0.2), color: "#bbb", dashed: true },
          { label: "SPY", points: ramp(0.1), color: "#00f" },
        ]}
      />,
    );

  it("says where each line ends on its legend entry", () => {
    const out = render();
    expect(out).toMatch(/Mine<\/span><strong class="pf-legend-value">30\.0%</);
    expect(out).toMatch(/SPY<\/span><strong class="pf-legend-value">10\.0%</);
  });

  it("draws the focal line last, heavier, with a dot where it ends", () => {
    const out = render();
    const order = [...out.matchAll(/data-series="([^"]+)"/g)].map((m) => m[1]);
    expect(order.at(-1)).toBe("Mine");
    expect(out).toMatch(/data-series="Mine"[^>]*stroke-width="2.25"/);
    expect(out).toMatch(/data-series="SPY"[^>]*stroke-width="1.5"/);
    expect(out.match(/<circle/g)).toHaveLength(1);
  });

  it("keys a solid line by a stroke and the backtest by a dashed one", () => {
    const out = render();
    expect(out.match(/pf-swatch pf-swatch-line/g)).toHaveLength(2);
    expect(out.match(/pf-swatch pf-swatch-dashed/g)).toHaveLength(1);
  });

  it("labels the value axis with the tick format, not the reading's", () => {
    const out = render();
    expect(out).toMatch(/text-anchor="end"[^>]*>10%</);
    expect(out).not.toMatch(/text-anchor="end"[^>]*>10\.0%</);
  });

  it("is a focusable, named plot", () => {
    const out = render("Return vs benchmarks");
    expect(out).toMatch(
      /<svg[^>]*role="img"[^>]*aria-label="Return vs benchmarks: Mine 30.0%/,
    );
    expect(out).toMatch(/<svg[^>]*tabindex="0"/);
  });

  it("plots euros won with gain: the axis and the legend in money", () => {
    // A -50% month on €10 in, then +30% on €1,000: in percent the dip is the
    // chart's extreme; in euros it is a €5 blip under a €300 gain.
    const invested = dates.map((_, i) => (i < 30 ? 10 : 1000));
    const points = dates.map((_, i) => (i < 30 ? -0.5 : 0.3));
    const out = renderToStaticMarkup(
      <ReturnLines
        dates={dates}
        format={(v) => `${(v * 100).toFixed(1)}%`}
        tickFormat={(v) => `€${Math.round(v)}`}
        formatDate={(iso) => iso.slice(0, 7)}
        plot="gain"
        money={{
          invested,
          money: (v, signed) => `${signed && v > 0 ? "+" : ""}€${Math.round(v)}`,
          change: (v) => `${v}`,
          labels: { invested: "In", value: "Value", gain: "Gain", versus: "vs" },
        }}
        series={[{ label: "Mine", points, color: "#fff", focal: true }]}
      />,
    );
    expect(out).toMatch(/Mine<\/span><span class="pf-muted">\+€300</);
    expect(out).toMatch(/text-anchor="end"[^>]*>€100</);
    expect(out).not.toMatch(/>-?\d+%</);
  });
});

describe("narrow plots", () => {
  const label = (props: Partial<Parameters<typeof AxisLabel>[0]>) =>
    renderToStaticMarkup(
      <svg>
        <AxisLabel text="10k" at={100} left={8} right={342} {...props} />
      </svg>,
    );

  it("centres a gutter label on its line, right-aligned", () => {
    expect(label({ left: 64 })).toMatch(/x="58" y="104"[^>]*text-anchor="end"/);
  });

  it("sits an inside label on its line, haloed, and starts it at the plot's edge", () => {
    const out = label({ inside: true });
    expect(out).toMatch(/x="12" y="96"[^>]*text-anchor="start"[^>]*class="pf-halo"/);
    // The rates' side hangs from the right edge instead.
    expect(label({ inside: true, side: "right" })).toMatch(
      /x="338" y="96"[^>]*text-anchor="end"/,
    );
  });

  it("drops a label on the top edge under its line rather than past the card", () => {
    expect(label({ inside: true, at: 8, top: 8 })).toMatch(/y="20"/);
  });

  it("keeps every chart's legend in a scroller and its plot a scrub surface", () => {
    const out = renderToStaticMarkup(
      <PeriodBars
        periods={[
          {
            period: "2024",
            realized_gain: 1,
            deductible_loss: 0,
            recovered_loss: 0,
            net_taxable: 1,
          } as unknown as TaxPeriod,
        ]}
        labels={{ gains: "Gains", losses: "Losses", recovered: "Rec", net: "Net" }}
        money={(v) => `€${v}`}
      />,
    );
    expect(out).toContain('class="pf-legend-strip ag-fade-x"');
    expect(out).toContain('class="pf-plot pf-scrub"');
    // Drawn 1:1 at the measured width (the fallback, here): no scaled frame.
    expect(out).toContain('viewBox="0 0 720 240"');
  });
});

describe("Waterfall", () => {
  const money = (v: number, signed = false) =>
    `${signed && v > 0 ? "+" : ""}${Math.round(v)} €`;
  const bars: WaterfallBar[] = [
    { key: "start", label: "Start", kind: "total", amount: 1000 },
    { key: "contributions", label: "Deposits", kind: "step", amount: 500 },
    { key: "price", label: "Prices", kind: "step", amount: -200 },
    { key: "end", label: "End", kind: "total", amount: 1300 },
  ];

  it("draws one labelled bar per entry, steps signed, totals plain", () => {
    const html = renderToStaticMarkup(
      <Waterfall bars={bars} money={money} summary="what moved" />,
    );
    for (const label of ["Start", "Deposits", "Prices", "End"]) {
      expect(html).toContain(`>${label}<`);
    }
    expect(html).toContain("+500 €");
    expect(html).toContain("-200 €");
    expect(html).toContain("1300 €");
    expect(html).toContain('aria-label="what moved"');
  });

  it("is nothing when there are no bars", () => {
    expect(renderToStaticMarkup(<Waterfall bars={[]} money={money} summary="" />)).toBe(
      "",
    );
  });
});

describe("waterfallBars", () => {
  const data = {
    base: "EUR",
    window: "1y",
    start: "2025-01-01",
    end: "2026-01-01",
    start_value: 1000,
    contributions: 500,
    price: -200,
    fx: 0,
    dividends: 40,
    fees: -5,
    other: 0,
    paid_out: -40,
    end_value: 1295,
    contributors: [],
    detractors: [],
    movers: [],
    result: 0,
    missing: [],
  };

  it("adds up to the end value and drops the steps that are zero", () => {
    const out = waterfallBars(
      data,
      (k) => k,
      (k) => k,
    );
    expect(out.map((b) => b.key)).toEqual([
      "start",
      "contributions",
      "price",
      "dividends",
      "fees",
      "paid_out",
      "end",
    ]);
    const steps = out
      .filter((b) => b.kind === "step")
      .reduce((a, b) => a + b.amount, 0);
    expect(out[0]!.amount + steps).toBe(out[out.length - 1]!.amount);
  });
});
