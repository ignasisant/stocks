/**
 * A price chart in the drawer: what the A2UI `Chart` component draws.
 *
 * The closes are the server's (`stocks/chat/charts.py`, off the Ticker page's
 * own download), never a model's: asked for a chart, a model with nothing to
 * draw with draws one anyway, in ASCII, from figures it half-remembers. Here it
 * is told the chart is drawn and quotes the same figures this line runs
 * through.
 *
 * It borrows the Ticker page's primitives (`pages/ticker/plot.tsx`) — the
 * scale, the grid, the tooltip — but not its fixed 760-unit frame: scaled down
 * into a 380px drawer, that frame's 11px labels would print at five. The frame
 * here is the width the chart actually has, measured, so a label is the size
 * it says.
 *
 * One series is drawn by session, as the Ticker page draws it: a weekend is
 * not a flat stretch of line. Two or three are drawn by time and rebased to
 * the change since the window opened — a share and an exchange rate have no
 * axis in common, and a coin that trades on Saturdays must not slide out of
 * step with a stock that does not.
 *
 * A line marked `index` is a growth index from 100, which has no price to
 * print — the tooltip gives it the change alone, under the name the server
 * sent. A line marked `money` is an amount: the reader's book, what it was
 * worth each day, and the same money in an index (`daily_book.versus`). The
 * tooltip prints the amounts, the money put in by then and the gap between
 * the two; a measured span, what each made net of that money.
 */

import { useId, useMemo, useState } from "react";
import {
  Chart,
  EndLabels,
  Legend,
  Tooltip,
  YGrid,
  bounds,
  frame,
  plotWidth,
  scale,
  spoken,
  summary,
  type TipLine,
} from "../pages/ticker/plot";
import { ticks } from "../ui/chart/ticks";
import "../pages/ticker/ticker.css";
import { useLang, useT } from "../shell/i18n";
import { chart as palette, seriesColors } from "../shell/theme";
import { useWidth } from "../shell/useWidth";
import { AREA, DOT, LINE } from "../ui/chart/marks";
import { num } from "../shell/numbers";
import { money } from "../shell/format";
import { MASK, amountsHidden } from "../shell/privacy";

export type Line = {
  symbol: string;
  currency?: string;
  dates: string[];
  values: number[];
  /** Shown in place of the symbol: the book is "Your portfolio". */
  label?: string;
  /** A growth index, not a price: only its change means anything. */
  index?: boolean;
  /** An amount each day, in `currency`: the book's value, or the same money
   * in an index. */
  money?: boolean;
  /** The book only: the money put in by each date, net of withdrawals. */
  injected?: number[];
  /** The same money in an index: the day it was first bought. */
  opens?: string;
};

const named = (line: Line) => line.label || line.symbol;

/** The most points a chart also offers as a table. */
const TABLE_MAX = 40;

/** What the chart is drawn at before it has been measured, and on the server. */
const FALLBACK = 360;

const time = (stamp: string) =>
  Date.parse(stamp.length > 10 ? stamp : `${stamp}T00:00`);

/** A close in `lang` (the account's by default): 1,1249, 182,50, 95.120. */
export function price(value: number, lang?: string): string {
  const size = Math.abs(value);
  const digits = size < 10 ? 4 : size < 10_000 ? 2 : 0;
  return num(value, digits, lang);
}

const change = (value: number, digits = 1, lang?: string) =>
  `${value >= 0 ? "+" : ""}${num(value * 100, digits, lang)}%`;

/** An axis label: as few decimals as the step between gridlines needs. */
function axis(lo: number, hi: number, rebased: boolean, lang: string) {
  const [a = 0, b = 1] = ticks(lo, hi, 4);
  const step = Math.abs(b - a) || 1;
  const digits = Math.max(0, Math.ceil(-Math.log10(rebased ? step * 100 : step)));
  return rebased
    ? (value: number) => change(value, digits, lang)
    : (value: number) => num(value, digits, lang);
}

function dater(lang: string, first: string, last: string) {
  const span = time(last) - time(first);
  const day = 86_400_000;
  const intraday = first.length > 10;
  const options: Intl.DateTimeFormatOptions =
    intraday && span <= 1.5 * day
      ? { hour: "2-digit", minute: "2-digit" }
      : span > 400 * day
        ? { month: "short", year: "2-digit" }
        : { day: "numeric", month: "short" };
  const short = new Intl.DateTimeFormat(lang || undefined, options);
  const long = new Intl.DateTimeFormat(lang || undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
    ...(intraday ? { hour: "2-digit", minute: "2-digit" } : {}),
  });
  const at = (stamp: string) => new Date(time(stamp));
  return {
    short: (stamp: string) => short.format(at(stamp)),
    long: (stamp: string) => long.format(at(stamp)),
  };
}

/** The index in `xs` nearest `x`; `xs` ascending. */
function nearest(xs: number[], x: number): number {
  let lo = 0;
  let hi = xs.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if ((xs[mid] as number) < x) lo = mid;
    else hi = mid;
  }
  return Math.abs((xs[hi] as number) - x) < Math.abs((xs[lo] as number) - x) ? hi : lo;
}

export function LineChart({
  series,
  rebased,
  label,
}: {
  series: Line[];
  /** Drawn as the change since the first close, which several lines need. */
  rebased: boolean;
  label: string;
}) {
  const t = useT();
  const lang = useLang();
  const [node, width] = useWidth(FALLBACK);
  const [hover, setHover] = useState<number | null>(null);
  // Two places being compared (`Chart`'s `onSpan`), in viewBox x, in order.
  const [span, setSpan] = useState<[number, number] | null>(null);
  const colors = palette();

  const lines = useMemo(
    () =>
      series
        .map((line) => {
          const n = Math.min(line.dates.length, line.values.length);
          const dates = line.dates.slice(0, n);
          const raw = line.values.slice(0, n).map(Number);
          const base = raw[0] || 1;
          return {
            ...line,
            dates,
            raw,
            ys: rebased ? raw.map((value) => value / base - 1) : raw,
            ts: dates.map(time),
          };
        })
        .filter((line) => line.raw.length >= 2),
    [series, rebased],
  );
  const fadeId = `ag-chat-fade-${useId().replace(/[^\w-]/g, "")}`;
  // One price takes its move's sign over the window, as everywhere a price is
  // drawn. Several are told apart instead, each in its series hue, which holds
  // up for every kind of colour vision; an index keeps its own slot, so SPY
  // reads as SPY here too. Solid throughout: a dash says forecast, and every
  // line here is a record.
  const byName = seriesColors(lines.map((line) => line.symbol));
  const hue = (line: (typeof lines)[number]) => {
    if (lines.length === 1 && !line.index && !line.money) {
      const up = (line.raw[line.raw.length - 1] as number) >= (line.raw[0] as number);
      return up ? colors.candleUp : colors.candleDown;
    }
    return byName[line.symbol] ?? colors.textMuted;
  };
  const range = useMemo(() => bounds(lines.map((line) => line.ys)), [lines]);
  const first = lines[0];
  if (!first || !range) return null;

  const box = frame({
    width,
    height: Math.round(Math.min(260, Math.max(160, width * 0.55))),
    left: rebased ? 44 : 50,
    right: 8,
    top: 8,
    bottom: 22,
  });
  const inner = plotWidth(box);
  const byTime = lines.length > 1;
  const t0 = Math.min(...lines.map((line) => line.ts[0] as number));
  const t1 = Math.max(...lines.map((line) => line.ts[line.ts.length - 1] as number));
  const xTime = scale(t0, t1, box.left, box.left + inner);
  const xIndex = scale(0, first.raw.length - 1, box.left, box.left + inner);
  const xs = lines.map((line) =>
    byTime ? line.ts.map(xTime) : line.ts.map((_, i) => xIndex(i)),
  );
  const y = scale(range.lo, range.hi, box.height - box.bottom, box.top);
  // Amounts read in thousands on the axis; the tooltip has them in full.
  const format = lines.every((line) => line.money)
    ? (value: number) =>
        amountsHidden()
          ? MASK
          : new Intl.NumberFormat(lang || undefined, {
              notation: "compact",
              maximumFractionDigits: 1,
            }).format(value)
    : axis(range.lo, range.hi, rebased, lang);
  const dates = dater(
    lang,
    first.dates[0] as string,
    first.dates[first.dates.length - 1] as string,
  );

  const points = (at: number) => {
    const line = lines[at];
    const across = xs[at];
    if (!line || !across) return "";
    return line.ys
      .map((v, i) => `${(across[i] as number).toFixed(1)},${y(v).toFixed(1)}`)
      .join(" ");
  };
  const bottom = (box.height - box.bottom).toFixed(1);
  const area = byTime
    ? ""
    : `M${box.left},${bottom} L${points(0).replace(/ /g, " L")} L${(box.left + inner).toFixed(1)},${bottom} Z`;

  // Under the pointer: the nearest session of each line.
  const picked =
    hover === null ? null : lines.map((_, at) => nearest(xs[at] as number[], hover));
  const lead = picked?.[0] ?? 0;
  const cash = (amount: number | undefined, line: Line, signed = false) =>
    money(amount, {
      currency: line.currency || "EUR",
      lang,
      signed: signed ? "always" : false,
    }) ?? "";
  const toned = (amount: number) => (amount >= 0 ? ("up" as const) : ("down" as const));
  // The money the book had in, which the index line was bought with too.
  const flows = lines.find((line) => line.injected?.length)?.injected;
  const row = (
    label: string,
    text: string,
    extra?: Partial<TipLine>,
    tone?: "up" | "down",
  ) => ({
    text: `${label}  ${text}`,
    ...extra,
    parts: [
      { text: `${label}  `, tone: "dim" as const },
      { text, bold: true, ...(tone ? { tone } : {}) },
    ],
  });
  const tip: TipLine[] = picked
    ? lines.flatMap((line, at): TipLine[] => {
        const i = picked[at] as number;
        const value = line.raw[i] as number;
        const swatch = byTime ? hue(line) : undefined;
        if (line.money) {
          const put = line.injected?.[i];
          return [
            row(named(line), cash(value, line), { swatch }),
            ...(put === undefined
              ? []
              : [row(t("home.chart_injected"), cash(put, line))]),
          ];
        }
        // Since the window opened, whichever axis the line is drawn on.
        const swing = value / (line.raw[0] as number) - 1;
        const tone = swing >= 0 ? ("up" as const) : ("down" as const);
        if (line.index)
          return [
            {
              text: `${named(line)}  ${change(swing, 1, lang)}`,
              swatch,
              parts: [
                { text: `${named(line)}  `, tone: "dim" as const },
                { text: change(swing, 1, lang), bold: true, tone },
              ],
            },
          ];
        return [
          {
            text: `${named(line)}  ${price(value, lang)}`,
            swatch,
            parts: [
              { text: `${named(line)}  `, tone: "dim" as const },
              { text: price(value, lang), bold: true },
              { text: `  ${change(swing, 1, lang)}`, tone },
            ],
          },
        ];
      })
    : [];
  // The book against the same money in the index: what the picks made.
  const [mine, theirs] = lines;
  if (picked && mine?.money && theirs?.money) {
    const gap =
      (mine.raw[picked[0] as number] as number) -
      (theirs.raw[picked[1] as number] as number);
    tip.push(row(t("home.chart_gap"), cash(gap, mine, true), {}, toned(gap)));
  }
  // Between two places: each line's nearest session at either end, and what
  // it did across them. A span of one place is a mouse anchor just dropped.
  const ends = span
    ? lines.map((_, at): [number, number] => [
        nearest(xs[at] as number[], span[0]),
        nearest(xs[at] as number[], span[1]),
      ])
    : null;
  const [from, to]: [number, number] = ends?.[0] ?? [0, 0];
  const measured = ends !== null && to > from ? ends : null;
  const spanTip: TipLine[] = measured
    ? lines.map((line, at) => {
        const [a, b] = measured[at] as [number, number];
        const start = line.raw[a] as number;
        const end = line.raw[b] as number;
        const swatch = byTime ? hue(line) : undefined;
        if (line.money) {
          // Made, not moved: the money put in across the span is no gain.
          const put = flows ? (flows[b] ?? 0) - (flows[a] ?? 0) : 0;
          const made = end - start - put;
          return row(named(line), cash(made, line, true), { swatch }, toned(made));
        }
        const swing = start ? end / start - 1 : 0;
        const tone = swing >= 0 ? ("up" as const) : ("down" as const);
        const levels = line.index
          ? ""
          : `${price(start, lang)} → ${price(end, lang)}  `;
        return {
          text: `${named(line)}  ${levels}${change(swing, 1, lang)}`,
          swatch,
          parts: [
            { text: `${named(line)}  `, tone: "dim" as const },
            ...(levels ? [{ text: levels }] : []),
            { text: change(swing, 1, lang), bold: true, tone },
          ],
        };
      })
    : [];
  const clamp = (x: number) => Math.max(box.left, Math.min(box.left + inner, x));

  // Under ~300px the middle date crowds the two ends; the ends alone still
  // say what the window is.
  const xLabels = (inner < 300 ? [0, 1] : [0, 0.5, 1]).map((share) => {
    const i = Math.round((first.dates.length - 1) * share);
    return { x: (xs[0] as number[])[i] as number, stamp: first.dates[i] as string };
  });

  // The same numbers as a table, for a chart short enough to be read as one:
  // a day a row, a line a column, the lines' days merged.
  const stamps = [...new Set(lines.flatMap((line) => line.dates))].sort(
    (a, b) => time(a) - time(b),
  );
  const columns =
    stamps.length > TABLE_MAX
      ? []
      : lines.flatMap((line) => {
          const at = new Map(line.dates.map((stamp, i) => [stamp, i]));
          const column = (head: string, read: (i: number) => string) => ({
            head,
            read: (stamp: string) => {
              const i = at.get(stamp);
              return i === undefined ? "—" : read(i);
            },
          });
          const value = column(named(line), (i) => {
            const raw = line.raw[i] as number;
            if (line.money) return cash(raw, line);
            return rebased || line.index
              ? change(raw / (line.raw[0] as number) - 1, 1, lang)
              : price(raw, lang);
          });
          const put = line.injected;
          return put
            ? [
                value,
                column(t("home.chart_injected"), (i) => cash(put[i] as number, line)),
              ]
            : [value];
        });

  const plot = (
    <div className="tk-plot ag-a2ui-chart" ref={node}>
      <Chart
        frame={box}
        label={summary(
          label,
          dates.long(first.dates[0] as string),
          dates.long(first.dates[first.dates.length - 1] as string),
          lines
            .map((line) => {
              const end = line.raw[line.raw.length - 1] as number;
              return `${named(line)} ${change(end / (line.raw[0] as number) - 1, 1, lang)}`;
            })
            .join(", "),
        )}
        walk={{
          at: picked ? lead : null,
          last: first.raw.length - 1,
          set: (i) => setHover(i === null ? null : ((xs[0] as number[])[i] as number)),
        }}
        readout={
          picked && !measured
            ? spoken(dates.long(first.dates[lead] as string), tip)
            : null
        }
        onPointer={(x) => setHover(clamp(x))}
        onLeave={() => {
          setHover(null);
          setSpan(null);
        }}
        onSpan={(pair) =>
          setSpan(
            pair && [
              clamp(Math.min(pair[0], pair[1])),
              clamp(Math.max(pair[0], pair[1])),
            ],
          )
        }
      >
        <YGrid frame={box} lo={range.lo} hi={range.hi} format={format} count={4} />
        {rebased && range.lo < 0 && range.hi > 0 ? (
          <line
            className="tk-event"
            x1={box.left}
            x2={box.left + inner}
            y1={y(0)}
            y2={y(0)}
            stroke={colors.textMuted}
          />
        ) : null}
        <g
          className="ag-redraw"
          key={lines
            .map((line) => `${line.symbol}-${line.dates[0]}-${line.dates.length}`)
            .join("|")}
        >
          {area ? (
            <>
              <defs>
                <linearGradient id={fadeId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor={hue(first)} stopOpacity={AREA.top} />
                  <stop offset="1" stopColor={hue(first)} stopOpacity={AREA.bottom} />
                </linearGradient>
              </defs>
              <path d={area} fill={`url(#${fadeId})`} stroke="none" />
            </>
          ) : null}
          {lines.map((line, at) => (
            <polyline
              key={line.symbol}
              className="tk-line"
              points={points(at)}
              stroke={hue(line)}
              strokeWidth={lines.length > 1 ? LINE.secondary : LINE.primary}
            />
          ))}
          {lines.map((line, at) => {
            const end = line.ys.length - 1;
            return (
              <circle
                key={`end-${line.symbol}`}
                cx={(xs[at] as number[])[end]}
                cy={y(line.ys[end] as number)}
                r={DOT.r}
                fill={hue(line)}
                stroke={colors.surfaceCard}
                strokeWidth={DOT.ring}
              />
            );
          })}
        </g>
        {byTime ? (
          <EndLabels
            frame={box}
            items={lines.map((line) => ({
              y: y(line.ys[line.ys.length - 1] as number),
              text: named(line),
              // Words in the text's ink; the line's dot beside them says whose.
              // The variable, not its value: it follows a theme switch.
              color: "var(--ag-text-primary)",
            }))}
          />
        ) : null}
        {ends ? (
          <g className="tk-span">
            {measured ? (
              <rect
                x={(xs[0] as number[])[from]}
                y={box.top}
                width={
                  ((xs[0] as number[])[to] as number) -
                  ((xs[0] as number[])[from] as number)
                }
                height={box.height - box.bottom - box.top}
              />
            ) : null}
            {[from, to].map((i, slot) => (
              <line
                key={slot}
                x1={(xs[0] as number[])[i]}
                x2={(xs[0] as number[])[i]}
                y1={box.top}
                y2={box.height - box.bottom}
              />
            ))}
          </g>
        ) : null}
        {picked && !measured ? (
          <g>
            <line
              className={area ? "ag-cross ag-cross-area" : "ag-cross"}
              x1={(xs[0] as number[])[lead]}
              x2={(xs[0] as number[])[lead]}
              y1={box.top}
              y2={box.height - box.bottom}
            />
            {lines.map((line, at) => {
              const i = picked[at] as number;
              return (
                <circle
                  key={`at-${line.symbol}`}
                  cx={(xs[at] as number[])[i]}
                  cy={y(line.ys[i] as number)}
                  r={DOT.r}
                  fill={colors.surfacePage}
                  stroke={hue(line)}
                  strokeWidth={LINE.primary}
                />
              );
            })}
          </g>
        ) : null}
        <g className="tk-xlabels">
          {xLabels.map(({ x, stamp }, slot) => (
            <text
              key={stamp}
              x={x}
              y={box.height - 6}
              textAnchor={
                slot === 0 ? "start" : slot === xLabels.length - 1 ? "end" : "middle"
              }
            >
              {dates.short(stamp)}
            </text>
          ))}
        </g>
      </Chart>
      {measured ? (
        <Tooltip
          frame={box}
          x={
            (((xs[0] as number[])[from] as number) +
              ((xs[0] as number[])[to] as number)) /
            2
          }
          title={`${dates.long(first.dates[from] as string)} → ${dates.long(first.dates[to] as string)}`}
          lines={spanTip}
        />
      ) : picked ? (
        <Tooltip
          frame={box}
          x={(xs[0] as number[])[lead] as number}
          title={dates.long(first.dates[lead] as string)}
          lines={tip}
          more={tip.length > lines.length}
        />
      ) : null}
      {byTime ? (
        <Legend
          items={lines.map((line) => ({
            label: named(line),
            color: hue(line),
          }))}
        />
      ) : null}
    </div>
  );

  return (
    <>
      {plot}
      {columns.length ? (
        // Outside the plot, whose touch rule would hold a wide table still.
        <details className="ag-a2ui-data">
          <summary>{t("chat.chart_data")}</summary>
          <div className="ag-chat-tablewrap">
            <table className="ag-chat-table">
              <thead>
                <tr>
                  <th scope="col">{t("chat.chart_date")}</th>
                  {columns.map((column, i) => (
                    <th key={i} scope="col" className="ag-chat-right">
                      {column.head}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {stamps.map((stamp) => (
                  <tr key={stamp}>
                    <td>{dates.long(stamp)}</td>
                    {columns.map((column, i) => (
                      <td key={i} className="ag-chat-right">
                        {column.read(stamp)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
    </>
  );
}
