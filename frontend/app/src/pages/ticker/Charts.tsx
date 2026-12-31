/**
 * The charts that are not the price: reported vs projected results, the P/E
 * against its own history, a fund's sector sleeves, and insider flow by month.
 *
 * Two of these draw something a reader will act on, so both carry the caveat in
 * the picture rather than beside it: consensus bars are hatched, drawn past a
 * divider and named as consensus, and the P/E chart prints which filing feed
 * reconstructed it. A multiple with no provenance is a number somebody will
 * trade on.
 */

import { type CSSProperties, useMemo, useState } from "react";
import { useT } from "../../shell/i18n";
import { maybe, sectorKey } from "../sentiment/format";
import { chart as palette, series as seriesHues } from "../../shell/theme";
import { useWidth } from "../../shell/useWidth";
import { among, isString, useKept } from "../../shell/viewMemory";
import { barGrowth, compact, growthLabel, orElse, legend as legendOf } from "./format";
import {
  Chart,
  FillMark,
  Legend,
  Tooltip,
  YGrid,
  YLabels,
  bounds,
  frame,
  plotHeight,
  plotWidth,
  scale,
  spoken,
  summary,
  type TipLine,
} from "./plot";
import { fitHeight } from "../../ui/chart/fit";
import { Banner, Card, Empty, Note, Segmented, Subhead, useMobile } from "./ui";
import { Kpi, KpiGrid, bandTone } from "../../ui/Kpi";
import { BAR, DOT, LINE, barPath } from "../../ui/chart/marks";
import type { Financials, Fund, Insiders, Trade, Valuation } from "./types";
import { placeFills } from "./hover";
import { num } from "../../shell/numbers";
import { DASH, isNum, percent, shares } from "../../shell/format";

/** Where the layout reads as a phone: the page's own flag, or a card too
 *  narrow for a gutter of axis labels whichever the viewport says. */
// The right margin that holds the averages' names, and the least their baselines
// sit apart (a 11px label).
const AVG_TAG_ROOM = 124;
const AVG_TAG_GAP = 14;

const NARROW = 480;

/** The width these charts draw at before layout has measured them. */
const FALLBACK = 760;

/**
 * Every how-many-th label to print so none overprint: the longest label's
 * rough width (11px text, ~6.5 a character) over the room each one has.
 * Derived from the real band, so a chart is as dense as it can afford at
 * 330px and at 1400px alike.
 */
function stride(count: number, band: number, longest: number): number {
  return Math.max(1, Math.min(count, Math.ceil((longest * 6.5 + 10) / band)));
}

/** An axis label: `compact`, except that a zero is "0", not "0.00". */
const axisCompact = (value: number) => (value === 0 ? "0" : compact(value));

// ------------------------------------------------------------- results chart

/**
 * Reported years as grouped bars, consensus continuing them, and EPS in a
 * panel of its own underneath on the same years.
 *
 * EPS has its own panel, not a second axis over the bars: dollars-per-share
 * beside billions would flatline on the bar scale, and two scales on one plot
 * let any crossing of the line and a bar look like it means something. The
 * forecast bars are hatched and half-opaque, and
 * the tooltip names each one "consensus" where analysts were polled and
 * "extrapolated" once the path runs past the last published estimate and is
 * only a growth rate carried forward. Drawing those two alike is the whole
 * failure mode here.
 */
function Annual({ data }: { data: Financials }) {
  const t = useT();
  const mobile = useMobile();
  const colors = palette();
  const hues = seriesHues();
  const epsColor = hues[2] ?? colors.brandAccent;
  const [hover, setHover] = useState<number | null>(null);
  const [node, measured] = useWidth(FALLBACK);
  const narrow = mobile || measured < NARROW;

  const years = data.annual.map((row) => row.year);
  const projection = data.projection.filter(
    (row) => row.revenue !== null || row.eps !== null,
  );
  const periods = [...years, ...projection.map((row) => row.period)];

  const hasRevenue = data.annual.some((row) => row.revenue !== null);
  const hasIncome = data.annual.some((row) => row.net_income !== null);
  const revenue = [
    ...data.annual.map((row) => row.revenue),
    ...projection.map((row) => (hasRevenue ? row.revenue : null)),
  ];
  const income = [
    ...data.annual.map((row) => row.net_income),
    ...projection.map(() => null),
  ];
  const epsPoints = data.annual.filter((row) => row.eps !== null);
  // The consensus path stands on its own when the source carries no reported
  // EPS (Yahoo drops the row for some filers): the panel shows the forecast
  // alone rather than none.
  const hasEps = epsPoints.length > 0 || projection.some((row) => row.eps !== null);
  const eps = [
    ...data.annual.map((row) => row.eps),
    ...projection.map((row) => (hasEps ? row.eps : null)),
  ];
  const epsLow = [
    ...data.annual.map(() => null),
    ...projection.map((row) => (hasEps ? row.eps_low : null)),
  ];
  const epsHigh = [
    ...data.annual.map(() => null),
    ...projection.map((row) => (hasEps ? row.eps_high : null)),
  ];

  const bars = [
    ...(hasRevenue
      ? [
          {
            key: "revenue",
            values: revenue,
            color: hues[0] ?? colors.info,
            label: t("ticker.revenue"),
          },
        ]
      : []),
    ...(hasIncome
      ? [
          {
            key: "income",
            values: income,
            color: hues[1] ?? colors.info,
            label: t("ticker.net_income"),
          },
        ]
      : []),
  ];

  const money_ = bounds(
    bars.map((one) => one.values),
    { zero: true, pad: 0.12 },
  );
  const epsRange = hasEps
    ? bounds([eps, epsLow, epsHigh], { zero: true, pad: 0.12 })
    : null;
  if (!money_ && !epsRange) return null;

  // Drawn at the real width, one unit a pixel. Narrow, the axes move inside
  // the plot (`YGrid inside`) so the gutter shrinks to nothing. With EPS the
  // card is taller and its bottom third is the EPS panel, the gap above it
  // holding the panel's name.
  const box = frame({
    width: measured,
    height: epsRange ? fitHeight(measured, 400, 320) : fitHeight(measured, 320, 240),
    left: narrow ? 8 : 52,
    right: narrow ? 8 : 16,
    bottom: 30,
    top: 24,
  });
  const split = 26;
  const epsHeight = epsRange ? Math.round((plotHeight(box) - split) * 0.36) : 0;
  const barsBox = epsRange ? { ...box, bottom: box.bottom + epsHeight + split } : box;
  const epsBox = { ...box, top: box.height - box.bottom - epsHeight };
  const left = money_ ?? { lo: 0, hi: 1 };
  const y = scale(left.lo, left.hi, barsBox.height - barsBox.bottom, barsBox.top);
  const yEps = epsRange
    ? scale(epsRange.lo, epsRange.hi, epsBox.height - epsBox.bottom, epsBox.top)
    : null;
  const epsFormat = (value: number) =>
    value === 0 ? "0" : num(value, Math.abs(value) >= 10 ? 0 : 1);

  const band = plotWidth(box) / Math.max(1, periods.length);
  const xOf = (index: number) => box.left + (index + 0.5) * band;
  // Capped so a handful of years on a wide card stay bars, not slabs, with
  // a gap of the card between the two bars of one year.
  const gaps = BAR.gap * Math.max(0, bars.length - 1);
  const width = Math.max(
    1,
    Math.min(BAR.max, (band * 0.7 - gaps) / Math.max(1, bars.length)),
  );
  const group = width * bars.length + gaps;
  const every = stride(
    periods.length,
    band,
    Math.max(1, ...periods.map((period) => period.length)),
  );

  const kindOf = (index: number): string => {
    const row = projection[index - years.length];
    if (!row) return t("ticker.k_reported");
    return row.revenue_extrapolated || row.eps_extrapolated
      ? t("ticker.k_extrapolated")
      : t("ticker.k_consensus");
  };

  // Year-over-year per bar. The first forecast bar is measured against the
  // last *reported* year, and each later one against the forecast before it —
  // see `barGrowth`. Printed over the last filed year and the year under the
  // pointer only: a figure on every bar is a table drawn badly.
  const growth = bars.map((series) => barGrowth(series.values, years.length));

  const lines: TipLine[] = [];
  if (hover !== null) {
    bars.forEach((series, slot) => {
      const value = series.values[hover];
      lines.push({
        text: `${series.label} ${compact(value)} ${growthLabel(growth[slot]?.[hover] ?? null)}`.trim(),
      });
    });
    // The basis rides on the figure: filed EPS is statutory, the consensus is
    // usually adjusted, and the step between them can be accounting alone.
    const point = eps[hover];
    const basis = t(
      hover < years.length ? "ticker.eps_basis_reported" : "ticker.eps_basis_consensus",
    );
    if (isNum(point)) lines.push({ text: `EPS ${num(point, 2)} · ${basis}` });
  }

  // Whether the year was filed, polled or extrapolated rides on its title, so
  // the phone's readout cannot cut it; the three figures under it take two
  // lines there, which the strip holds room for.
  const heading =
    hover !== null && periods[hover] ? `${periods[hover]} · ${kindOf(hover)}` : "";
  const readoutRoom = { "--tk-readout": "62px" } as CSSProperties;

  return (
    <div className="tk-plot" ref={node} style={readoutRoom}>
      <Chart
        frame={box}
        label={summary(
          t("ticker.chart_annual_title"),
          periods[0] ?? "",
          periods[periods.length - 1] ?? "",
        )}
        walk={{ at: hover, last: periods.length - 1, set: setHover }}
        readout={hover !== null && periods[hover] ? spoken(heading, lines) : null}
        onPointer={(x) =>
          setHover(
            Math.max(
              0,
              Math.min(periods.length - 1, Math.floor((x - box.left) / band)),
            ),
          )
        }
        onLeave={() => setHover(null)}
      >
        <defs>
          {/* Hatched, so a forecast bar cannot be mistaken for a filed one even
              in a screenshot with no legend under it. */}
          <pattern
            id="tk-forecast"
            width="6"
            height="6"
            patternTransform="rotate(45)"
            patternUnits="userSpaceOnUse"
          >
            <rect width="6" height="6" fill={colors.surfaceCard} />
            <line
              x1="0"
              y1="0"
              x2="0"
              y2="6"
              stroke={colors.textMuted}
              strokeWidth="2"
            />
          </pattern>
        </defs>

        <YGrid
          frame={barsBox}
          lo={left.lo}
          hi={left.hi}
          format={axisCompact}
          count={narrow ? 3 : 4}
          inside={narrow}
        />
        {yEps && epsRange ? (
          <YGrid
            frame={epsBox}
            lo={epsRange.lo}
            hi={epsRange.hi}
            format={epsFormat}
            count={2}
            inside={narrow}
          />
        ) : null}
        {/* The zero rule: a loss below the axis has to be visibly below it. */}
        <line
          x1={box.left}
          x2={box.width - box.right}
          y1={y(0)}
          y2={y(0)}
          stroke={colors.border}
        />
        {yEps && epsRange && epsRange.lo < 0 ? (
          <line
            x1={box.left}
            x2={box.width - box.right}
            y1={yEps(0)}
            y2={yEps(0)}
            stroke={colors.border}
          />
        ) : null}

        {bars.map((series, slot) =>
          series.values.map((value, index) => {
            if (!isNum(value)) return null;
            const forecast = index >= years.length;
            const x = xOf(index) - group / 2 + slot * (width + BAR.gap);
            const shown =
              !narrow &&
              (index === hover || (hover === null && index === years.length - 1));
            const label = shown ? growthLabel(growth[slot]?.[index] ?? null) : null;
            // Outside the bar, on the side away from zero: a loss's label
            // hangs under it. Not on a phone, where the readout carries it.
            const labelY = value >= 0 ? y(value) - 4 : y(value) + 11;
            return (
              <g key={`${series.key}-${index}`}>
                <path
                  d={barPath(x, width, y(0), y(value))}
                  fill={forecast ? "url(#tk-forecast)" : series.color}
                  opacity={forecast ? 0.75 : 1}
                  stroke={forecast ? series.color : "none"}
                />
                {label ? (
                  <text
                    className="tk-bar-label"
                    x={x + width / 2}
                    y={labelY}
                    textAnchor="middle"
                  >
                    {label}
                  </text>
                ) : null}
              </g>
            );
          }),
        )}

        {/* The analyst range around the EPS path, anchored at the last reported
            point so it fans out of it rather than floating beside it. */}
        {yEps && epsHigh.some((one) => one !== null) ? (
          <path
            d={bandPath(epsHigh, epsLow, eps, years.length, xOf, yEps)}
            fill={epsColor}
            fillOpacity={0.15}
          />
        ) : null}

        {/* Solid over the filed years, dashed from the last of them on: a dash
            says forecast, so only the forecast wears it. */}
        {yEps
          ? runs(eps).flatMap((run) => {
              const filed = run.filter((i) => i < years.length);
              const ahead = run.filter((i) => i >= years.length - 1);
              const at = (part: number[]) =>
                part.map((i) => `${xOf(i)},${yEps(eps[i] as number)}`).join(" ");
              return [
                filed.length > 1 ? (
                  <polyline
                    key={`eps-${run[0]}`}
                    className="tk-line"
                    points={at(filed)}
                    stroke={epsColor}
                    strokeWidth={LINE.primary}
                  />
                ) : null,
                ahead.length > 1 ? (
                  <polyline
                    key={`eps-ahead-${run[0]}`}
                    className="tk-line"
                    points={at(ahead)}
                    stroke={epsColor}
                    strokeWidth={LINE.primary}
                    strokeDasharray="5 4"
                  />
                ) : null,
              ];
            })
          : null}
        {yEps && hover !== null && isNum(eps[hover]) ? (
          <circle
            cx={xOf(hover)}
            cy={yEps(eps[hover] as number)}
            r={DOT.r}
            fill={colors.surfaceCard}
            stroke={epsColor}
            strokeWidth={LINE.primary}
          />
        ) : null}

        {/* Where reported stops and consensus starts, said in the picture. */}
        {projection.length ? (
          <line
            className="tk-event"
            x1={box.left + years.length * band}
            x2={box.left + years.length * band}
            y1={box.top}
            y2={box.height - box.bottom}
            stroke={colors.textMuted}
          />
        ) : null}

        {/* The EPS panel's name, in the gap over it. */}
        {yEps ? (
          <g className="tk-grid">
            <text x={box.left + (narrow ? 2 : 0)} y={epsBox.top - 8} textAnchor="start">
              EPS
            </text>
          </g>
        ) : null}

        <g className="tk-xlabels">
          {periods.map((period, index) =>
            index % every === 0 ? (
              <text key={period} x={xOf(index)} y={box.height - 8} textAnchor="middle">
                {period}
              </text>
            ) : null,
          )}
        </g>
        <YLabels
          frame={barsBox}
          lo={left.lo}
          hi={left.hi}
          format={axisCompact}
          count={narrow ? 3 : 4}
          inside={narrow}
        />
        {yEps && epsRange ? (
          <YLabels
            frame={epsBox}
            lo={epsRange.lo}
            hi={epsRange.hi}
            format={epsFormat}
            count={2}
            inside={narrow}
          />
        ) : null}
      </Chart>

      {hover !== null && periods[hover] ? (
        <Tooltip frame={box} x={xOf(hover)} title={heading} lines={lines} />
      ) : null}

      <Legend
        items={[
          ...bars.map((series) => ({
            // Reported years only: the legend's "latest" and CAGR are claims
            // about what was filed, and letting the consensus tail in would
            // print next year's forecast as the company's latest revenue.
            label: legendOf(series.label, series.values.slice(0, years.length), t),
            color: series.color,
          })),
          ...(epsPoints.length
            ? [{ label: t("ticker.eps_reported"), color: epsColor }]
            : []),
          ...(projection.length
            ? [
                {
                  label: t("ticker.eps_consensus"),
                  color: epsColor,
                  dashed: true,
                },
              ]
            : []),
        ]}
      />
    </div>
  );
}

/** A series' contiguous runs of known values, so a gap stays a gap. */
function runs(values: (number | null)[]): number[][] {
  const out: number[][] = [];
  let run: number[] = [];
  values.forEach((value, index) => {
    if (isNum(value)) run.push(index);
    else {
      if (run.length > 1) out.push(run);
      run = [];
    }
  });
  if (run.length > 1) out.push(run);
  return out;
}

/** The high/low ribbon, closed back along the low and anchored at the last
 *  reported point. */
function bandPath(
  high: (number | null)[],
  low: (number | null)[],
  centre: (number | null)[],
  anchor: number,
  xOf: (index: number) => number,
  y: (value: number) => number,
): string {
  const at = anchor - 1;
  const start = centre[at];
  const top: string[] = [];
  const bottom: string[] = [];
  if (isNum(start)) {
    top.push(`${xOf(at)},${y(start)}`);
    bottom.push(`${xOf(at)},${y(start)}`);
  }
  high.forEach((value, index) => {
    const floor = low[index];
    if (!isNum(value) || !isNum(floor)) return;
    top.push(`${xOf(index)},${y(value)}`);
    bottom.push(`${xOf(index)},${y(floor)}`);
  });
  if (top.length < 2) return "";
  return `M ${top.join(" L ")} L ${bottom.reverse().join(" L ")} Z`;
}

function Quarterly({ data }: { data: Financials }) {
  const t = useT();
  const mobile = useMobile();
  const colors = palette();
  // EPS in the hue the annual view gives it: the same figure, the same colour.
  const epsColor = seriesHues()[2] ?? colors.brandAccent;
  const [hover, setHover] = useState<number | null>(null);
  const [node, measured] = useWidth(FALLBACK);
  const narrow = mobile || measured < NARROW;
  const rows = data.quarterly_eps;
  const values = rows.map((row) => row.eps);
  const box = frame({
    width: measured,
    height: fitHeight(measured, 280, 230),
    left: narrow ? 8 : 52,
    right: narrow ? 8 : 16,
    bottom: 30,
  });
  const range = bounds([values], { zero: true });
  if (!range) return null;
  const y = scale(range.lo, range.hi, box.height - box.bottom, box.top);
  const band = plotWidth(box) / Math.max(1, rows.length);
  const xOf = (index: number) => box.left + (index + 0.5) * band;
  const every = stride(
    rows.length,
    band,
    Math.max(1, ...rows.map((row) => row.period.length)),
  );
  const point = hover === null ? null : values[hover];
  const tipLines = [{ text: `EPS ${isNum(point) ? num(point, 2) : DASH}` }];

  return (
    <div className="tk-plot" ref={node}>
      <Chart
        frame={box}
        label={summary(
          t("ticker.chart_quarterly_title"),
          rows[0]?.period ?? "",
          rows[rows.length - 1]?.period ?? "",
        )}
        walk={{ at: hover, last: rows.length - 1, set: setHover }}
        readout={
          hover !== null && rows[hover]
            ? spoken(rows[hover]?.period ?? "", tipLines)
            : null
        }
        onPointer={(x) =>
          setHover(
            Math.max(0, Math.min(rows.length - 1, Math.floor((x - box.left) / band))),
          )
        }
        onLeave={() => setHover(null)}
      >
        <YGrid
          frame={box}
          lo={range.lo}
          hi={range.hi}
          format={(v) => num(v, 2)}
          count={narrow ? 3 : 4}
          inside={narrow}
        />
        {runs(values).map((run) => (
          <polyline
            key={`q-${run[0]}`}
            className="tk-line"
            points={run.map((i) => `${xOf(i)},${y(values[i] as number)}`).join(" ")}
            stroke={epsColor}
            strokeWidth={LINE.primary}
          />
        ))}
        <g className="tk-xlabels">
          {rows.map((row, index) =>
            index % every === 0 ? (
              <text
                key={row.period}
                x={xOf(index)}
                y={box.height - 8}
                textAnchor="middle"
              >
                {row.period}
              </text>
            ) : null,
          )}
        </g>
        <YLabels
          frame={box}
          lo={range.lo}
          hi={range.hi}
          format={(v) => num(v, 2)}
          count={narrow ? 3 : 4}
          inside={narrow}
        />
      </Chart>
      {hover !== null && rows[hover] ? (
        <Tooltip
          frame={box}
          x={xOf(hover)}
          title={rows[hover]?.period ?? ""}
          lines={tipLines}
        />
      ) : null}
    </div>
  );
}

export function FinancialsChart({ data }: { data: Financials }) {
  const t = useT();
  const hasAnnual = data.annual.some(
    (row) => row.revenue !== null || row.net_income !== null || row.eps !== null,
  );
  const hasQuarterly = data.quarterly_eps.length > 0;
  const [view, setView] = useKept<"annual" | "quarterly">(
    "ticker.financials.view",
    hasAnnual ? "annual" : "quarterly",
    among(["annual", "quarterly"] as const),
  );
  const showing = view === "annual" && hasAnnual ? "annual" : "quarterly";
  if (!hasAnnual && !hasQuarterly) return null;

  return (
    <Card
      fold="results"
      title={t(
        showing === "annual"
          ? "ticker.chart_annual_title"
          : "ticker.chart_quarterly_title",
      )}
    >
      {/* Only offered when there are two views. One view with a control that
          does nothing is worse than no control. */}
      {hasAnnual && hasQuarterly ? (
        <div className="tk-controls">
          <Segmented
            label={t("ticker.financials_view")}
            options={["annual", "quarterly"] as const}
            value={showing}
            onChange={setView}
            format={(one) => t(`ticker.view_${one}`)}
          />
        </div>
      ) : null}
      {showing === "annual" ? <Annual data={data} /> : <Quarterly data={data} />}
      {showing === "annual" && data.projection.length > 0 ? (
        <Note>{t("ticker.annual_caption")}</Note>
      ) : null}
      {showing === "annual" && data.source ? (
        <Note>{t("ticker.annual_source", { source: data.source })}</Note>
      ) : null}
    </Card>
  );
}

// ------------------------------------------------------------ P/E vs history

export function ValuationChart({
  data,
  fundamentalPe,
  trades = [],
}: {
  data: Valuation;
  /** The KPI grid's P/E (TTM), for the divergence warning below. */
  fundamentalPe: number | null;
  /** The reader's own buys and sells, marked at the multiple of their day. */
  trades?: Trade[];
}) {
  const t = useT();
  const mobile = useMobile();
  const colors = palette();
  const [range, setRange] = useKept("ticker.valuation.range", "5y", isString);
  const [hover, setHover] = useState<number | null>(null);
  // On a wrapper that is always there: the chart itself comes and goes with
  // the range, and the width is measured once, on mount.
  const [node, measured] = useWidth(FALLBACK);
  const narrow = mobile || measured < NARROW;

  const window =
    data.windows.find((one) => one.window === range) ??
    data.windows.find((one) => one.window === "5y") ??
    data.windows[0];

  const kept = useMemo(() => {
    const last = data.dates[data.dates.length - 1];
    if (!window || last === undefined) return [];
    const floor = Date.parse(last) - window.days * 86_400_000;
    return data.dates
      .map((day, index) => ({
        day,
        value: data.pe[index] ?? null,
        recurring: data.recurring_pe[index] ?? null,
      }))
      .filter((row) => Date.parse(row.day) >= floor);
  }, [data, window]);
  // Each fill sits on the line at its day's multiple, not at a P/E worked out
  // from the fill's own price: the series' close is split-adjusted and in the
  // listing's currency, and a fill can be neither. A fill on a loss-making
  // stretch has no multiple and is left off.
  const fills = useMemo(
    () =>
      placeFills(
        trades,
        kept.map((row) => row.day),
      ).filter((fill) => isNum(kept[fill.index]?.value)),
    [trades, kept],
  );

  // No feed had the quarters. Said outright rather than left as an empty panel,
  // which would read as a P/E that never moved.
  if (!data.source) {
    return (
      <Card fold="valuation" title={t("ticker.valuation_history")}>
        <Empty>{t("ticker.pe_insufficient")}</Empty>
      </Card>
    );
  }
  if (!window) return null;

  // Where today's multiple sits inside its own distribution, on the app's
  // 80/20 bands. The reading rides the tooltip: the pill has to stay short
  // enough for a tile.
  const percentile = window.percentile;
  const band =
    percentile === null
      ? null
      : percentile >= 80
        ? { tone: "red", tip: "ticker.pe_above_avg" }
        : percentile <= 20
          ? { tone: "green", tip: "ticker.pe_below_avg" }
          : { tone: "gray", tip: "ticker.pe_inline_avg" };

  // Around earnings the two P/Es legitimately diverge: Yahoo's TTM EPS picks up
  // a press-released quarter weeks before the filing lands in EDGAR, and this
  // series only steps on filing dates. Flagged so the gap reads as vintage.
  const divergence =
    fundamentalPe && fundamentalPe > 0 && data.current && data.current > 0
      ? Math.abs(data.current - fundamentalPe) / fundamentalPe
      : 0;

  const values = kept.map((row) => row.value);
  const recurringValues = kept.map((row) => row.recurring);
  const hasRecurring = recurringValues.some((value) => isNum(value));
  // Two lines, two identities: the first two series hues, so the GAAP line and
  // the one without one-offs (and each one's average) never read as one.
  const hues = seriesHues();
  const gaapColor = hues[0] ?? colors.brandAccent;
  const recurringColor = hues[1] ?? colors.warn;
  const recurringMean = hasRecurring ? window.recurring_mean : null;
  const box = frame({
    width: measured,
    height: fitHeight(measured, 260, 230),
    left: narrow ? 8 : 52,
    // Room at the right for the averages' names, which a phone drops: there the
    // tooltip and the tiles say them.
    right: narrow ? 8 : AVG_TAG_ROOM,
    bottom: 30,
  });
  const span = bounds([
    values,
    recurringValues,
    window.mean === null ? [] : [window.mean],
    recurringMean === null ? [] : [recurringMean],
  ]);
  const y = span ? scale(span.lo, span.hi, box.height - box.bottom, box.top) : null;
  const band_ = plotWidth(box) / Math.max(1, kept.length);
  const tipTitle = hover === null ? "" : (kept[hover]?.day.slice(0, 10) ?? "");
  // One row per line, keyed by its own swatch (solid for GAAP, dashed for the
  // one without one-offs, as on the chart): a muted name, the bold figure, and
  // that line's own average beside it. Text stays in the text inks; the swatch
  // carries the identity.
  const peRow = (
    name: string,
    value: number | null | undefined,
    mean: number | null,
    swatch: string,
    mark: "line" | "dashed",
  ): TipLine[] => {
    if (!isNum(value)) return [];
    const figure = num(value, 1);
    const avg = mean === null ? "" : t("ticker.pe_avg_line", { avg: num(mean, 1) });
    return [
      {
        text: `${name} ${figure}${avg ? `, ${avg}` : ""}`,
        parts: [
          { text: `${name} ` },
          { text: figure, bold: true },
          ...(avg ? [{ text: ` · ${avg}`, tone: "dim" as const }] : []),
        ],
        swatch,
        mark,
      },
    ];
  };
  const gaapName = t("ticker.pe_tip_gaap");
  const recurringName = t("ticker.pe_tip_recurring");
  const tipLines: TipLine[] =
    hover === null
      ? []
      : [
          ...peRow(gaapName, values[hover], window.mean, gaapColor, "line"),
          ...(hasRecurring
            ? peRow(
                recurringName,
                recurringValues[hover],
                recurringMean,
                recurringColor,
                "dashed",
              )
            : []),
          ...fills
            .filter((fill) => fill.index === hover)
            .map((fill) => ({
              text: t(
                fill.trade.action === "buy"
                  ? "ticker.pe_fill_buy"
                  : "ticker.pe_fill_sell",
                { qty: shares(fill.trade.quantity, { fixed: true }) ?? DASH },
              ),
              swatch: fill.trade.action === "buy" ? colors.candleUp : colors.candleDown,
            })),
        ];
  const xOf = (index: number) => box.left + (index + 0.5) * band_;

  // The averages are named on the chart, in the margin at the right end of
  // their own line, in the text ink (the line's colour is the swatch, not the
  // type). Two close averages are pushed apart so their names never overprint.
  const avgLabels: { key: string; y: number; text: string }[] = (() => {
    if (!y || narrow) return [];
    const rows = [
      window.mean === null
        ? null
        : { key: "gaap", at: y(window.mean), name: gaapName, mean: window.mean },
      recurringMean === null
        ? null
        : {
            key: "rec",
            at: y(recurringMean),
            name: recurringName,
            mean: recurringMean,
          },
    ]
      .filter((row) => row !== null)
      .sort((a, b) => a.at - b.at);
    let floor = -Infinity;
    return rows.map((row) => {
      const at = Math.max(row.at, floor + AVG_TAG_GAP);
      floor = at;
      return {
        key: row.key,
        y: at + 4,
        text: `${row.name} ${t("ticker.pe_avg_line", { avg: num(row.mean, 1) })}`,
      };
    });
  })();

  return (
    <Card fold="valuation" title={t("ticker.valuation_history")}>
      <div className="tk-controls">
        <Segmented
          label={t("ticker.pe_range")}
          options={data.windows.map((one) => one.window)}
          value={window.window}
          onChange={setRange}
        />
      </div>

      <KpiGrid>
        <Kpi
          label={t("ticker.kpi_pe_current")}
          help={t("ticker.kpi_pe_current_help")}
          value={data.current === null ? DASH : num(data.current, 1)}
          chip={
            data.current_verdict
              ? {
                  // The band's label arrives in English, as the KPI grid's do.
                  text: orElse(
                    t,
                    `ticker.verdict_${data.current_verdict.replace(/ /g, "_")}`,
                    data.current_verdict,
                  ),
                  tone: bandTone(data.current_tone),
                }
              : null
          }
        />
        <Kpi
          label={t("ticker.kpi_pe_avg", { rng: window.window })}
          help={t("ticker.kpi_pe_avg_help")}
          value={window.mean === null ? DASH : num(window.mean, 1)}
        />
        {recurringMean === null ? null : (
          <Kpi
            label={t("ticker.kpi_pe_avg_recurring", { rng: window.window })}
            help={t("ticker.kpi_pe_avg_recurring_help")}
            value={num(recurringMean, 1)}
          />
        )}
        <Kpi
          label={t("ticker.kpi_pe_premium")}
          help={t("ticker.kpi_pe_premium_help") + (band ? ` — ${t(band.tip)}` : "")}
          value={
            window.premium === null
              ? DASH
              : `${window.premium >= 0 ? "+" : ""}${num(window.premium * 100, 1)}%`
          }
          chip={
            band && percentile !== null
              ? {
                  text: t("ticker.pe_percentile", { p: num(percentile, 0) }),
                  tone: bandTone(band.tone),
                }
              : null
          }
        />
      </KpiGrid>

      {divergence > 0.2 ? (
        <Banner tone="warn">
          {t("ticker.pe_divergence", {
            cur: num(data.current ?? 0, 1),
            fund: num(fundamentalPe ?? 0, 1),
            diff: num(divergence * 100, 0),
          })}
        </Banner>
      ) : null}

      <div ref={node}>
        <Subhead>{t("ticker.chart_pe_title")}</Subhead>
        {span && y && kept.length > 1 ? (
          <div className="tk-plot">
            <Chart
              frame={box}
              label={summary(
                t("ticker.chart_pe_title"),
                kept[0]?.day.slice(0, 10) ?? "",
                kept[kept.length - 1]?.day.slice(0, 10) ?? "",
                data.current === null ? "" : `P/E ${num(data.current, 1)}`,
              )}
              walk={{ at: hover, last: kept.length - 1, set: setHover }}
              readout={
                hover !== null && kept[hover] ? spoken(tipTitle, tipLines) : null
              }
              onPointer={(x) =>
                setHover(
                  Math.max(
                    0,
                    Math.min(kept.length - 1, Math.floor((x - box.left) / band_)),
                  ),
                )
              }
              onLeave={() => setHover(null)}
            >
              <YGrid
                frame={box}
                lo={span.lo}
                hi={span.hi}
                format={(v) => num(v, 0)}
                count={narrow ? 3 : 4}
                inside={narrow}
              />
              {avgLabels.map((one) => (
                <text
                  key={one.key}
                  className="tk-avg-tag"
                  x={box.width - box.right + 6}
                  y={one.y}
                  textAnchor="start"
                  fill={colors.textMuted}
                >
                  {one.text}
                </text>
              ))}
              {window.mean !== null ? (
                <line
                  className="tk-event"
                  x1={box.left}
                  x2={box.width - box.right}
                  y1={y(window.mean)}
                  y2={y(window.mean)}
                  stroke={gaapColor}
                  strokeOpacity={0.7}
                />
              ) : null}
              {recurringMean !== null ? (
                <line
                  className="tk-event"
                  x1={box.left}
                  x2={box.width - box.right}
                  y1={y(recurringMean)}
                  y2={y(recurringMean)}
                  stroke={recurringColor}
                  strokeOpacity={0.7}
                />
              ) : null}
              {runs(values).map((run) => (
                <polyline
                  key={`pe-${run[0]}`}
                  className="tk-line"
                  points={run
                    .map((i) => `${xOf(i)},${y(values[i] as number)}`)
                    .join(" ")}
                  stroke={gaapColor}
                  strokeWidth={LINE.primary}
                />
              ))}
              {/* Recurring EPS, dashed over the GAAP line: same dates, same axis. */}
              {hasRecurring
                ? runs(recurringValues).map((run) => (
                    <polyline
                      key={`pe-rec-${run[0]}`}
                      className="tk-line"
                      points={run
                        .map((i) => `${xOf(i)},${y(recurringValues[i] as number)}`)
                        .join(" ")}
                      stroke={recurringColor}
                      strokeWidth={LINE.primary}
                      strokeDasharray="5 4"
                    />
                  ))
                : null}
              {/* The reader's fills, drawn as on the price chart. */}
              {fills.map((fill, at) => (
                <FillMark
                  key={`f-${fill.index}-${at}`}
                  x={xOf(fill.index)}
                  y={y(kept[fill.index]?.value as number)}
                  buy={fill.trade.action === "buy"}
                  color={
                    fill.trade.action === "buy" ? colors.candleUp : colors.candleDown
                  }
                  ring={colors.surfacePage}
                  active={hover === fill.index}
                />
              ))}
              {hover !== null ? (
                <line
                  className="ag-cross ag-cross-area"
                  x1={xOf(hover)}
                  x2={xOf(hover)}
                  y1={box.top}
                  y2={box.height - box.bottom}
                />
              ) : null}
              <g className="tk-xlabels">
                {[0, Math.floor(kept.length / 2), kept.length - 1].map((index) => {
                  const row = kept[index];
                  if (!row) return null;
                  return (
                    <text
                      key={`x-${index}`}
                      x={Math.min(
                        box.width - box.right - 24,
                        Math.max(box.left + 24, xOf(index)),
                      )}
                      y={box.height - 8}
                      textAnchor="middle"
                    >
                      {row.day.slice(0, 7)}
                    </text>
                  );
                })}
              </g>
              <YLabels
                frame={box}
                lo={span.lo}
                hi={span.hi}
                format={(v) => num(v, 0)}
                count={narrow ? 3 : 4}
                inside={narrow}
              />
            </Chart>
            {hover !== null && kept[hover] ? (
              <Tooltip frame={box} x={xOf(hover)} title={tipTitle} lines={tipLines} />
            ) : null}
            {hasRecurring ? (
              <Legend
                items={[
                  { label: t("ticker.pe_gaap"), color: gaapColor },
                  {
                    label: t("ticker.pe_recurring"),
                    color: recurringColor,
                    dashed: true,
                  },
                ]}
              />
            ) : null}
            {fills.length ? (
              <Legend
                items={[
                  ...(fills.some((fill) => fill.trade.action === "buy")
                    ? [
                        {
                          label: t("ticker.my_buys"),
                          color: colors.candleUp,
                          mark: "up" as const,
                        },
                      ]
                    : []),
                  ...(fills.some((fill) => fill.trade.action === "sell")
                    ? [
                        {
                          label: t("ticker.my_sells"),
                          color: colors.candleDown,
                          mark: "down" as const,
                        },
                      ]
                    : []),
                ]}
              />
            ) : null}
          </div>
        ) : (
          <Empty>{t("ticker.pe_insufficient")}</Empty>
        )}
      </div>
      {hasRecurring ? <Note>{t("ticker.pe_recurring_caption")}</Note> : null}
      {/* Which filing feed backed the reconstruction. Not a footnote. */}
      <Note>
        {t(data.basis === "annual" ? "ticker.pe_caption_annual" : "ticker.pe_caption", {
          source: data.source,
        })}
      </Note>
    </Card>
  );
}

// ------------------------------------------------------------- fund exposure

/**
 * A fund's sector weights as horizontal bars.
 *
 * Bars and not a donut, for the page's own reason: the question here is "how
 * big is the tech sleeve", which is a length comparison, and sector names are
 * too long to ride slices.
 */
export function FundExposure({ fund }: { fund: Fund }) {
  const t = useT();
  if (fund.sectors.length === 0) return null;
  const top = Math.max(...fund.sectors.map(([, weight]) => weight), 0) || 1;
  return (
    <>
      <Subhead>{t("ticker.fund_sectors")}</Subhead>
      <div className="tk-hbars">
        {fund.sectors.map(([label, weight]) => (
          <div className="tk-hbar" key={label}>
            <span className="tk-hbar-l">
              {maybe(t, `sentiment.sector_${sectorKey(label)}`) ?? label}
            </span>
            <span className="tk-hbar-track">
              <span
                className="tk-hbar-fill"
                style={{ width: `${(weight / top) * 100}%` }}
              />
            </span>
            <span className="tk-hbar-v">
              {percent(weight, { digits: 1, tight: true }) ?? DASH}
            </span>
          </div>
        ))}
      </div>
    </>
  );
}

// --------------------------------------------------------------- insider flow

/**
 * Open-market buy vs sell value by month — the balance over time, which a
 * single trailing-window net cannot show: three months of steady selling and
 * one large purchase net out to roughly nothing.
 *
 * Mirrored on one zero line: buys rise above it, sells hang below, so a month's
 * balance reads as which side is longer. The axis prints amounts, unsigned.
 *
 * Open-market rows only, and no sale set up in advance or made to pay tax. A
 * grant is not a decision to buy, and counting it as one turns every vesting
 * date into insider conviction.
 */
export function InsiderFlow({ insiders }: { insiders: Insiders }) {
  const t = useT();
  const mobile = useMobile();
  const colors = palette();
  const [hover, setHover] = useState<number | null>(null);
  const [node, measured] = useWidth(FALLBACK);
  const narrow = mobile || measured < NARROW;

  const months = useMemo(() => {
    const cells = new Map<string, { buy: number; sell: number }>();
    for (const trade of insiders.trades) {
      if (!trade.is_open_market || !trade.date || !trade.value) continue;
      // A planned or tax sale is out of the tiles' net; out of the bars too.
      if (trade.basis === "plan" || trade.basis === "cover") continue;
      const month = trade.date.slice(0, 7);
      const cell = cells.get(month) ?? { buy: 0, sell: 0 };
      // The value is signed; both sides are kept as magnitudes, and the sell
      // side is turned below zero only where it is drawn.
      if (trade.value >= 0) cell.buy += trade.value;
      else cell.sell += -trade.value;
      cells.set(month, cell);
    }
    return [...cells.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [insiders.trades]);

  if (months.length === 0) return null;
  const ccy = insiders.trades[0]?.currency ?? "";
  const box = frame({
    width: measured,
    height: fitHeight(measured, 230, 210),
    left: narrow ? 8 : 52,
    right: narrow ? 8 : 16,
    bottom: 28,
    top: 14,
  });
  const range = bounds(
    [months.map(([, cell]) => cell.buy), months.map(([, cell]) => -cell.sell)],
    { zero: true, pad: 0.08 },
  );
  if (!range) return null;
  const y = scale(range.lo, range.hi, box.height - box.bottom, box.top);
  const band = plotWidth(box) / months.length;
  const xOf = (index: number) => box.left + (index + 0.5) * band;
  const width = Math.max(1, Math.min(BAR.max, band * 0.7));
  const unsigned = (value: number) => axisCompact(Math.abs(value));
  const every = stride(months.length, band, 7);
  const row = hover === null ? null : months[hover];
  const tipLines: TipLine[] = row
    ? [
        { text: `${t("ticker.buy")} ${compact(row[1].buy, ccy)}`, tone: "up" },
        { text: `${t("ticker.sell")} ${compact(row[1].sell, ccy)}`, tone: "down" },
      ]
    : [];

  return (
    <>
      <Subhead>{t("ticker.chart_insider_title", { ccy })}</Subhead>
      <div className="tk-plot" ref={node}>
        <Chart
          frame={box}
          label={summary(
            t("ticker.chart_insider_title", { ccy }),
            months[0]?.[0] ?? "",
            months[months.length - 1]?.[0] ?? "",
          )}
          walk={{ at: hover, last: months.length - 1, set: setHover }}
          readout={row ? spoken(row[0], tipLines) : null}
          onPointer={(x) =>
            setHover(
              Math.max(
                0,
                Math.min(months.length - 1, Math.floor((x - box.left) / band)),
              ),
            )
          }
          onLeave={() => setHover(null)}
        >
          <YGrid
            frame={box}
            lo={range.lo}
            hi={range.hi}
            format={unsigned}
            count={4}
            inside={narrow}
          />
          {months.map(([month, cell], index) => (
            <g key={month}>
              {cell.buy > 0 ? (
                <path
                  d={barPath(xOf(index) - width / 2, width, y(0), y(cell.buy))}
                  fill={colors.candleUp}
                />
              ) : null}
              {cell.sell > 0 ? (
                <path
                  d={barPath(xOf(index) - width / 2, width, y(0), y(-cell.sell))}
                  fill={colors.candleDown}
                />
              ) : null}
            </g>
          ))}
          <line
            x1={box.left}
            x2={box.width - box.right}
            y1={y(0)}
            y2={y(0)}
            stroke={colors.border}
          />
          <g className="tk-xlabels">
            {months.map(([month], index) =>
              index % every === 0 ? (
                <text key={month} x={xOf(index)} y={box.height - 8} textAnchor="middle">
                  {month}
                </text>
              ) : null,
            )}
          </g>
          <YLabels
            frame={box}
            lo={range.lo}
            hi={range.hi}
            format={unsigned}
            count={4}
            inside={narrow}
          />
        </Chart>
        {row ? (
          <Tooltip
            frame={box}
            x={xOf(hover as number)}
            title={row[0]}
            lines={tipLines}
          />
        ) : null}
        <Legend
          items={[
            { label: t("ticker.buy"), color: colors.candleUp },
            { label: t("ticker.sell"), color: colors.candleDown },
          ]}
        />
      </div>
    </>
  );
}
