/**
 * The price chart: the line or the candles, the moving averages over them, the
 * reader's own fills, and a marker on every dividend and results date.
 *
 * Plotted on the bar INDEX rather than on the timestamp. That is what closes
 * the weekend and overnight gaps — the same thing the API's `rangebreaks` do
 * for a Plotly axis — and it means a drag selects a span of bars, which is what
 * a reader is actually choosing.
 *
 * Two things here are the page's argument and not decoration. The event
 * markers carry their own line in the tooltip, because a spike beside an
 * earnings print is a different fact from a spike beside nothing. And the fills
 * are drawn on the reader's own chart, priced in today's shares — the server
 * scales them, since the ledger stores what was actually paid.
 */

import {
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useState,
} from "react";
import { chart as palette, token } from "../../shell/theme";
import { useLang } from "../../shell/i18n";
import { useWidth } from "../../shell/useWidth";
import {
  cycleLine,
  cycleTag,
  dividendLine,
  resultsLines,
  snap,
  type EventLine,
} from "./events";
import { latest, type Translate } from "./format";
import {
  averageRow,
  eventRows,
  fillRows,
  hoverTitle,
  fillLayer,
  placeFills,
  priceRows,
  rsiBand,
  rsiRow,
  volumeAverage,
  volumeRow,
  type Fill,
} from "./hover";
import { Skeleton } from "../../shell/Layout";
import { AREA, DOT, LINE } from "../../ui/chart/marks";
import { ticks } from "../../ui/chart/ticks";
import {
  Chart,
  EndLabels,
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
  tickDigits,
  type Frame,
  type TipLine,
} from "./plot";
import { fitHeight } from "../../ui/chart/fit";
import type { Marker, Overlay } from "./layout";
import type { Bars, CycleEvent, EarningsEvent, Trade } from "./types";
import { DASH, decimal, price as money, percent } from "../../shell/format";

const ALL_OVERLAYS: readonly Overlay[] = ["SMA20", "SMA50", "SMA200"];
const ALL_MARKERS: readonly Marker[] = ["results", "dividends"];

/**
 * A window wider than this (in days) drops the results marks and every
 * event's vertical: five years is twenty reports and twenty payouts, a
 * curtain of dotted lines over the price. Measured on what is on screen, so
 * a zoom back under it brings them back.
 */
const LONG_SPAN_DAYS = 3 * 365;

/** What `render` has no layout to measure: the width a test or the server sees. */
const FALLBACK_WIDTH = 760;
/**
 * The plot's height on a phone, whatever its width: the chart is what a phone
 * opens a ticker for, so it gets the room a broker app gives it rather than a
 * strip squared off the card's width.
 */
const PHONE_HEIGHT = 340;
/**
 * Pixels per bar under which a year or more is squeezed into the plot: the
 * daily zigzag is then thicker than the gaps it crosses, so the line draws
 * finer and the shape of the move reads instead of a tangle.
 */
const DENSE_BAND = 2.5;
/**
 * What a settled price plot holds under its figure: the RSI strip, its title
 * and the axis row. The wait keeps that room too, or the card grows by it the
 * moment the bars land.
 */
const SETTLED_EXTRA = 206;

/**
 * The RSI strip's height under the price: room for its name over a 0–100
 * band, never so much that it competes with the chart it annotates.
 */
const RSI_HEIGHT = 84;
const RSI_PHONE_HEIGHT = 84;
/** Room an axis label needs along the x axis, date and gap together. */
const LABEL_SLOT = 120;

/** Fewer bars than this in a drag is a mis-click, not a window somebody picked. */
const MIN_SPAN = 3;

// The one stand-in for a series the bars lack: a fresh `[]` each render would
// make every memo that reads it recompute.
const NONE: (number | null)[] = [];

/** How far from a fill's disc, in px, the pointer still reads that fill. */
const SNAP = 10;

/**
 * Set once the reader has measured between two dates: the hint under the chart
 * has done its job and stops taking a line under every chart after it.
 */
const LEARNED = "tk-span-learned";

function knowsSpan(): boolean {
  try {
    return window.localStorage.getItem(LEARNED) === "1";
  } catch {
    return false;
  }
}

/** A series split at its nulls, so a warm-up gap is a gap and not a straight line. */
function segments(values: (number | null)[], from: number, to: number): number[][] {
  const runs: number[][] = [];
  let run: number[] = [];
  for (let i = from; i <= to; i++) {
    const value = values[i];
    if (value === null || value === undefined) {
      if (run.length > 1) runs.push(run);
      run = [];
    } else {
      run.push(i);
    }
  }
  if (run.length > 1) runs.push(run);
  return runs;
}

/**
 * An axis label for a bar: the date, or the clock when the window is intraday.
 * Over several sessions a bare clock cannot say which day it belongs to, so
 * `days` adds the weekday and day number in front of it.
 */
export function labeller(
  lang: string,
  intraday: boolean,
  short = false,
  days = false,
): (stamp: string) => string {
  const day = new Intl.DateTimeFormat(lang || undefined, {
    weekday: "short",
    day: "numeric",
  });
  const format = new Intl.DateTimeFormat(
    lang || undefined,
    intraday
      ? { hour: "2-digit", minute: "2-digit" }
      : short
        ? { month: "short", year: "2-digit" }
        : { day: "numeric", month: "short", year: "2-digit" },
  );
  return (stamp: string) => {
    const at = Date.parse(stamp.replace(" ", "T"));
    if (Number.isNaN(at)) return stamp.slice(0, 10);
    const when = new Date(at);
    // Two formatters, not one: a single weekday+day+hour pattern comes out as
    // "7 Thu, 03:30 PM" in English.
    return intraday && days
      ? `${day.format(when)}, ${format.format(when)}`
      : format.format(when);
  };
}

/**
 * The price chart's slot while its bars load: a skeleton as tall as the plot
 * will be at this width, so the card does not grow under the reader when the
 * chart lands.
 */
export function PriceChartWait({ mobile }: { mobile: boolean }) {
  const [wrap, width] = useWidth(FALLBACK_WIDTH);
  return (
    <div
      className="tk-plot tk-plot-wait"
      ref={wrap}
      style={{
        minHeight: (mobile ? PHONE_HEIGHT : fitHeight(width, 340)) + SETTLED_EXTRA,
      }}
    >
      <Skeleton rows={8} />
    </div>
  );
}

/** What a series did between two of its bars. */
export type Move = { a: number; z: number; start: number; end: number; pct: number };

/**
 * The move between the first and last priced bars of `lo..hi`. Null rather
 * than zero whenever the window says nothing: fewer than two priced bars in
 * it, or a first price of zero. A gap is skipped rather than read as a price
 * — anchoring on one would invent a move.
 */
export function moveBetween(
  close: readonly (number | null | undefined)[],
  lo: number,
  hi: number,
): Move | null {
  let a = -1;
  let z = -1;
  for (let i = lo; i <= hi; i++) {
    const value = close[i];
    if (value === null || value === undefined) continue;
    if (a < 0) a = i;
    z = i;
  }
  const start = a < 0 ? null : close[a];
  const end = z < 0 ? null : close[z];
  if (a < 0 || z === a || !start || end === null || end === undefined) return null;
  return { a, z, start, end, pct: (end / start - 1) * 100 };
}

/**
 * The stretch a drag or two fingers cover, in bar order, or null while it is
 * still a single bar (a press that has not moved yet).
 */
export function stretch(
  pair: { from: number; to: number } | null,
): { a: number; b: number } | null {
  if (!pair || pair.from === pair.to) return null;
  return { a: Math.min(pair.from, pair.to), b: Math.max(pair.from, pair.to) };
}

/**
 * How far apart two bars are, in the unit a reader counts in: trading
 * sessions on a daily chart, weeks or months on the coarser "max" one, and on
 * an intraday chart the market time between them — or the sessions, once the
 * two ends fall on different days and the overnight gap would make a clock
 * figure meaningless. A count of "bars" said nothing without knowing what a
 * bar was on this range.
 */
export function spanLength(
  dates: readonly string[],
  interval: string,
  a: number,
  z: number,
  t: Translate,
): string {
  const gap = z - a;
  const count = (unit: string, n: number) =>
    n === 1 ? t(`ticker.span_${unit}_one`) : t(`ticker.span_${unit}_n`, { n });
  if (interval === "1wk") return count("weeks", gap);
  if (interval === "1mo") return count("months", gap);
  const clock = /^(\d+)([mh])$/.exec(interval);
  if (!clock) return count("sessions", gap);
  const dayA = (dates[a] ?? "").slice(0, 10);
  const dayZ = (dates[z] ?? "").slice(0, 10);
  if (dayA !== dayZ) {
    const days = new Set(dates.slice(a, z + 1).map((stamp) => stamp.slice(0, 10)));
    return count("sessions", days.size - 1);
  }
  const step = Number(clock[1]) * (clock[2] === "h" ? 60 : 1);
  const total = gap * step;
  const h = Math.floor(total / 60);
  const m = total % 60;
  return h === 0
    ? t("ticker.span_minutes", { m })
    : t("ticker.span_hours", { h, m: String(m).padStart(2, "0") });
}

/** Whether a stretch is wide enough to zoom into rather than a mis-click. */
export function zoomable(span: { a: number; b: number } | null): boolean {
  return span !== null && span.b - span.a >= MIN_SPAN;
}

/** A zoomed window's move, its ends already dated for the reader. */
export type ChartWindow = { pct: number; start: string; end: string };

/**
 * What a finger on a phone's chart points at, for the price figure over it to
 * print in place of the live one: the bar's close and its move on the close
 * before, or a measured stretch's last close and its move over the stretch.
 * `pct` is a fraction, as the day change is; `detail` is the candle's
 * open/high/low, or the stretch's length.
 */
export type ChartRead = {
  title: string;
  price: number | null;
  pct: number | null;
  detail: string;
};

export function PriceChart({
  bars,
  events,
  cycle = [],
  trades,
  avgCost,
  candles,
  overlays: shown = ALL_OVERLAYS,
  rsi = false,
  markers = ALL_MARKERS,
  mobile,
  onWindow,
  controls,
  onRead,
  t,
}: {
  bars: Bars;
  events: EarningsEvent[];
  /** A coin's halvings, ETF approvals, the Merge — drawn when `markers` says. */
  cycle?: CycleEvent[];
  trades: Trade[];
  /** The blended entry, so a single lot can be read against the position. */
  avgCost: number | null;
  candles: boolean;
  /**
   * The averages this kind of asset is read by (`layout.ts`). A money-market
   * fund's price is a straight line: an average laid over it is a second
   * straight line that says nothing.
   */
  overlays?: readonly Overlay[];
  /** Whether this kind is read with an RSI strip under the price (`layout.ts`). */
  rsi?: boolean;
  /** The corporate events worth a vertical on this kind of chart. */
  markers?: readonly Marker[];
  mobile: boolean;
  /**
   * The zoomed window's move, or null when the whole range is on screen: the
   * price figure over the chart reads the stretch the chart shows, not the
   * range the pills say it came from.
   */
  onWindow?: (window: ChartWindow | null) => void;
  /** The range and chart type, right under the axis and above the legend. */
  controls?: ReactNode;
  /**
   * On a phone, where the price figure sits just over the chart: the reading
   * goes up there instead of into a strip over the plot, and the plot keeps
   * no room for one. A fill or an event under the finger still opens over
   * the plot, since the figure has no room for them.
   */
  onRead?: (read: ChartRead | null) => void;
  t: Translate;
}) {
  const lang = useLang();
  // The area fade's gradient id; React's ids carry colons, which `url(#…)`
  // does not want.
  const fadeId = `tk-fade-${useId().replace(/[^\w-]/g, "")}`;
  const colors = palette();
  const smaLong = token("sma-long", colors.textMuted);

  const n = bars.dates.length;
  const [zoom, setZoom] = useState<{ from: number; to: number } | null>(null);
  const [drag, setDrag] = useState<{ from: number; to: number } | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  // Where the pointer is over the plot, in viewBox units: a mouse reads its
  // bar in a card beside the pointer. Null for a keyboard step or the RSI
  // strip, which read in the strip instead.
  const [aim, setAim] = useState<number | null>(null);
  // Two bars being compared (`Chart`'s `onSpan`), in bar order.
  const [span, setSpan] = useState<{ a: number; b: number } | null>(null);
  // On a phone, the last stretch two fingers measured: it outlives the lift
  // and the reading's dismissal, so the zoom button under the chart can still
  // act on it — a finger drag there has to scroll the page, never brush.
  const [pick, setPick] = useState<{ a: number; b: number } | null>(null);
  const [wrap, width] = useWidth(FALLBACK_WIDTH);
  // What the reader switched off in the legend: overlay keys and marker kinds.
  // Rewards start off: a staking book has one most days, which strings them
  // along the whole price line. The 200-day average starts off on a phone,
  // where three lines and the price are more than a 350px plot can carry.
  const [hidden, setHidden] = useState<ReadonlySet<string>>(
    () => new Set(mobile ? ["rewards", "SMA200"] : ["rewards"]),
  );
  // The average a legend entry is pointed at: drawn up, the others faded, so
  // one of three thin lines can be followed across the plot.
  const [focus, setFocus] = useState<string | null>(null);
  const [learned, setLearned] = useState(knowsSpan);
  const learn = () => {
    if (learned) return;
    setLearned(true);
    try {
      window.localStorage.setItem(LEARNED, "1");
    } catch {
      // Private window: the hint just stays.
    }
  };
  const toggle = (key: string) =>
    setHidden((now) => {
      const next = new Set(now);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  // A new range is a new set of bars, and the window somebody dragged out of
  // the old ones does not survive it: keeping the zoom would apply yesterday's
  // bar indices to a different series, and keeping the readout would caption
  // the chart with a change it no longer shows.
  useEffect(() => {
    setZoom(null);
    setDrag(null);
    setSpan(null);
    setPick(null);
  }, [bars]);

  const from = zoom ? Math.max(0, zoom.from) : 0;
  const to = zoom ? Math.min(n - 1, zoom.to) : n - 1;

  const close = bars.series.Close ?? NONE;
  const intradayBars = /[mh]$/.test(bars.interval);
  useEffect(() => {
    if (!onWindow) return;
    const move = zoom ? moveBetween(close, from, to) : null;
    if (!move) {
      onWindow(null);
      return;
    }
    const format = labeller(lang, intradayBars);
    onWindow({
      pct: move.pct,
      start: format(bars.dates[move.a] ?? ""),
      end: format(bars.dates[move.z] ?? ""),
    });
  }, [zoom, from, to, bars, close, lang, intradayBars, onWindow]);
  // Gone with the chart (a new range loading): the figure goes back to the range.
  useEffect(() => () => onWindow?.(null), [onWindow]);
  const open = bars.series.Open ?? NONE;
  const high = bars.series.High ?? NONE;
  const low = bars.series.Low ?? NONE;
  const volume = bars.series.Volume ?? NONE;
  const days = useMemo(
    () => bars.dates.map((stamp) => stamp.slice(0, 10)),
    [bars.dates],
  );
  const daily = bars.interval === "1d";
  /**
   * A range whose bars are shorter than a day is one where several of them
   * share a calendar date, so the axis has to say the clock instead.
   *
   * Matched on the trailing unit, not the leading digits: `analysis.history`
   * quotes minutes as "5m" and "30m", and a month would be "1mo" — a test that
   * read the number first would label a five-minute chart in days.
   */
  const intraday = intradayBars;

  // Drawn at the width the card really has, so a unit is a pixel and the
  // labels print at the size they say. On a phone the plot runs to the card's
  // edges (`.tk-plot-hero`) and the y labels move inside it: a 48px gutter is a
  // seventh of the screen. Its insets are the card's padding, so the first
  // date and the labels line up with the text over them.
  const box = frame({
    width,
    height: mobile ? PHONE_HEIGHT : fitHeight(width, 340),
    left: mobile ? 12 : 48,
    // The last point's dot needs its radius and ring and no more: every pixel
    // here is a pixel less of chart on a phone.
    right: mobile ? 8 : 14,
    // Room over the plot for the events' letter tags.
    top: 20,
    bottom: 26,
  });
  const inner = plotWidth(box);
  const band = inner / Math.max(1, to - from + 1);
  const xOf = (index: number) => box.left + (index - from + 0.5) * band;
  /**
   * Where an event's diamond sits: 1% over its bar's high — above the candle
   * it annotates, never on it. The close on a bar with no high, which a line
   * chart's series can be.
   */
  const diamondY = useCallback(
    (index: number) => (high[index] ?? close[index] ?? 0) * 1.01,
    [high, close],
  );

  // Every buy and sell dated inside the range, on the bar it belongs to, so an
  // entry older than the window is off its left edge rather than stacked onto
  // the first candle.
  const placed = useMemo<Fill[]>(() => placeFills(trades, days), [trades, days]);
  // The legend switches the reader's own buys and sells on and off like any
  // other layer; a hidden side leaves the plot, the readout and the y range.
  const fills = useMemo(
    () => placed.filter((fill) => !hidden.has(fillLayer(fill.trade))),
    [placed, hidden],
  );

  const long =
    (Date.parse(days[to] ?? "") - Date.parse(days[from] ?? "")) / 86_400_000 >
    LONG_SPAN_DAYS;

  const marks = useMemo(() => {
    const lines = new Map<number, EventLine[]>();
    const kinds = new Map<number, "dividend" | "results" | "cycle">();
    // The letter a cycle vertical carries: one event per bar is all a coin
    // has ever had, and the last one written wins if that ever changes.
    const tags = new Map<number, string>();
    (markers.includes("dividends") ? (bars.dividends ?? []) : []).forEach(
      (value, index) => {
        const day = days[index];
        if (!value || day === undefined) return;
        const at = close[index] ?? null;
        const exDate = daily || intraday ? day : null;
        lines.set(index, [
          ...(lines.get(index) ?? []),
          dividendLine(value, at, exDate, t),
        ]);
        kinds.set(index, "dividend");
      },
    );
    const first = days[0] ?? "";
    const last = days[days.length - 1] ?? "";
    for (const event of markers.includes("results") && !long ? events : []) {
      if (event.date < first || event.date > last) continue;
      const index = snap(days, event.date);
      lines.set(index, [
        ...(lines.get(index) ?? []),
        ...resultsLines(event, close, index, daily, t),
      ]);
      kinds.set(index, "results");
    }
    for (const event of markers.includes("cycle") ? cycle : []) {
      if (event.date < first || event.date > last) continue;
      const line = cycleLine(event.kind, event.date, t);
      if (!line) continue;
      const index = snap(days, event.date);
      lines.set(index, [...(lines.get(index) ?? []), line]);
      kinds.set(index, "cycle");
      tags.set(index, cycleTag(event.kind));
    }
    return { lines, kinds, tags };
  }, [bars.dividends, days, close, events, cycle, markers, daily, intraday, long, t]);

  // The report still to come: past the last bar there is no bar to hang a
  // vertical on, so the plot's right edge carries it, dated, while the window
  // runs to the latest bar.
  const upcomingResults =
    markers.includes("results") && to === n - 1
      ? (events
          .filter(
            (event) =>
              event.reported_eps === null && event.date > (days[n - 1] ?? "9999"),
          )
          .map((event) => event.date)
          .sort()[0] ?? null)
      : null;
  const nextResults = hidden.has("results") ? null : upcomingResults;

  /** A bar's marker kind, unless the reader switched that kind off. */
  const kindAt = (index: number) => {
    const kind = marks.kinds.get(index);
    return kind && !hidden.has(kind) ? kind : undefined;
  };
  const visibleMarks = [...marks.kinds.entries()].filter(
    ([, kind]) => !hidden.has(kind),
  );

  // Results take the brand hue, which no line on a share's chart wears: in
  // SMA50's blue a results mark read as part of that average. Cycle events
  // share it, but they only exist on a coin, which has no results.
  const markColor = (kind: "dividend" | "results" | "cycle") =>
    kind === "dividend" ? colors.warn : colors.brandAccent;

  // The y range spans everything drawn in the window, as Plotly's autorange
  // does: the price, the averages, the fills (a lot bought below this year's
  // low still shows, at the price it was bought at) and the event diamonds a
  // step above their bar's high. Leaving the fills out is how a marker ends up
  // drawn off the plot, which reads as a fill that is not there.
  const range = useMemo(() => {
    const window = <T,>(series: (T | null | undefined)[]) => series.slice(from, to + 1);
    const price = candles
      ? [window(high), window(low), window(close)]
      : [window(close)];
    const overlays = shown
      .filter((key) => !hidden.has(key))
      .map((key) => bars.series[key])
      .filter((series): series is (number | null)[] => Boolean(series))
      .map((series) => window(series));
    const marked = fills
      .filter((fill) => fill.index >= from && fill.index <= to)
      .map((fill) => fill.trade.price);
    const diamonds = [...marks.kinds.entries()]
      .filter(([index, kind]) => index >= from && index <= to && !hidden.has(kind))
      .map(([index]) => index)
      .map((index) => diamondY(index));
    return bounds([...price, ...overlays, marked, diamonds]);
  }, [
    bars.series,
    shown,
    hidden,
    candles,
    close,
    high,
    low,
    from,
    to,
    fills,
    marks,
    diamondY,
  ]);

  // What a pointer move never changes, built once per window and size: the
  // y scale, the price line's runs and the area under them, each average's
  // runs as point strings, and the candles. A hover re-renders the whole
  // component (the crosshair and the readout are its state), and rebuilding
  // every point of three averages on each mouse move was most of the frame
  // on a long window. Null when there is nothing to draw: a hook has to run
  // before the early return below.
  const baseline = box.height - box.bottom;
  const drawing = useMemo(() => {
    if (!range) return null;
    const yAt = scale(range.lo, range.hi, baseline, box.top);
    const x = (index: number) => box.left + (index - from + 0.5) * band;
    const point = (series: (number | null)[], index: number) =>
      `${x(index).toFixed(1)},${yAt(series[index] as number).toFixed(1)}`;
    const trace = (series: (number | null)[]) =>
      segments(series, from, to).map((run) => ({
        head: run[0] ?? from,
        points: run.map((index) => point(series, index)).join(" "),
      }));
    // A squeezed window draws the price eased: the daily zigzag is finer than
    // a pixel there, so a light binomial pass (ends kept exact, so the dot is
    // the real last price) leaves the shape of the move and drops the fuzz.
    // The readout and crosshair still read the real bars.
    const dense = band < DENSE_BAND;
    // The window is about a pixel and a half of bars: wide where a lot of days
    // share a pixel, none where each has its own.
    const half = dense ? Math.max(1, Math.round(0.75 / band)) : 0;
    const eased = (_index: number, run: number[], at: number) => {
      const v = close[run[at] as number] as number;
      if (!dense || at === 0 || at === run.length - 1) return v;
      // Shrinks at the ends so the first and last bars stay put.
      const w = Math.min(half, at, run.length - 1 - at);
      let sum = 0;
      for (let k = at - w; k <= at + w; k += 1)
        sum += close[run[k] as number] as number;
      return sum / (2 * w + 1);
    };
    const drawn = (run: number[]) =>
      run.map((index, at) => {
        const once = eased(index, run, at);
        return `${x(index).toFixed(1)},${yAt(once).toFixed(1)}`;
      });
    const priceTrace = () =>
      segments(close, from, to).map((run) => ({
        head: run[0] ?? from,
        points: drawn(run).join(" "),
      }));
    // The area fade runs against an invisible baseline pinned at the window's
    // low. Filling to zero would drag the axis down and flatten a £200 stock's
    // whole year into the top inch of the card.
    const area = segments(close, from, to)
      .map((run) => {
        const head = run[0];
        const tail = run[run.length - 1];
        if (head === undefined || tail === undefined) return "";
        const path = drawn(run).join(" L ");
        return `M ${x(head).toFixed(1)},${baseline.toFixed(1)} L ${path} L ${x(tail).toFixed(1)},${baseline.toFixed(1)} Z`;
      })
      .join(" ");
    const averages = new Map<Overlay, { head: number; points: string }[]>();
    for (const key of shown) {
      const series = bars.series[key];
      if (series) averages.set(key, trace(series));
    }
    const candleMarks = candles
      ? Array.from({ length: to - from + 1 }, (_, offset) => {
          const index = from + offset;
          const o = open[index];
          const c = close[index];
          const h = high[index];
          const l = low[index];
          if (o == null || c == null || h == null || l == null) return null;
          const up = c >= o;
          const color = up ? colors.candleUp : colors.candleDown;
          const width = Math.max(1, band * 0.62);
          const top = yAt(Math.max(o, c));
          const height = Math.max(1, Math.abs(yAt(o) - yAt(c)));
          return (
            <g key={`c-${index}`}>
              <line
                x1={x(index)}
                x2={x(index)}
                y1={yAt(h)}
                y2={yAt(l)}
                stroke={color}
                strokeWidth={1}
              />
              {/* A rising candle is hollow, a falling one solid — the
                convention that tells them apart without the hue. Too thin
                to show a hollow, both stay solid. */}
              <rect
                x={x(index) - width / 2}
                y={top}
                width={width}
                height={height}
                fill={up && width >= 4 ? colors.surfaceCard : color}
                stroke={color}
                strokeWidth={up && width >= 4 ? 1 : 0}
              />
            </g>
          );
        })
      : [];
    return { y: yAt, traces: priceTrace(), area, averages, candleMarks };
  }, [
    range,
    baseline,
    box.top,
    box.left,
    band,
    from,
    to,
    close,
    open,
    high,
    low,
    candles,
    shown,
    bars.series,
    colors.candleUp,
    colors.candleDown,
    colors.surfaceCard,
  ]);

  // A span of one bar is a mouse anchor just dropped: until the pointer moves
  // off it there is nothing to compare, and the bar reads as usual.
  // A drag reads like a measure while it is happening: the change over the
  // stretch it covers, live, so the window is chosen by what it shows rather
  // than released blind and read afterwards.
  const dragged = stretch(drag);
  const marked = dragged ?? (span && span.b > span.a ? span : null);
  const measure = marked ? moveBetween(close, marked.a, marked.b) : null;

  // A phone with somewhere to print it reads in the price figure over the
  // chart, and the strip opens only for what that figure cannot carry: a fill
  // or an event on the bar.
  const heading = mobile && !!onRead;
  let read: ChartRead | null = null;
  if (heading && measure) {
    read = {
      title: `${hoverTitle(bars.dates[measure.a] ?? "", intraday)} → ${hoverTitle(bars.dates[measure.z] ?? "", intraday)}`,
      price: measure.end,
      pct: measure.pct / 100,
      detail: spanLength(bars.dates, bars.interval, measure.a, measure.z, t),
    };
  } else if (heading && hover !== null) {
    const value = close[hover] ?? null;
    const prev = hover > 0 ? (close[hover - 1] ?? null) : null;
    read = {
      title: hoverTitle(bars.dates[hover] ?? "", intraday),
      price: value,
      pct: value !== null && prev ? value / prev - 1 : null,
      detail: candles
        ? t("ticker.hover_ohlc", {
            open: money(open[hover] ?? null, { digits: 2 }) ?? DASH,
            high: money(high[hover] ?? null, { digits: 2 }) ?? DASH,
            low: money(low[hover] ?? null, { digits: 2 }) ?? DASH,
          })
        : "",
    };
  }
  const readKey = read ? [read.title, read.price, read.pct, read.detail].join("|") : "";
  useEffect(() => {
    onRead?.(read);
    // Keyed by what it says: `read` is a new object on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readKey, onRead]);
  // Gone with the chart: the figure goes back to the live price.
  useEffect(() => () => onRead?.(null), [onRead]);

  if (!range || n === 0 || !drawing) return null;

  const { y, traces, area, averages: averageRuns, candleMarks } = drawing;
  const dateLabel = labeller(lang, intraday);
  // The window on screen, not the whole fetch: zoomed into one session the
  // clock alone is enough again.
  const manyDays =
    intraday &&
    (bars.dates[from] ?? "").slice(0, 10) !== (bars.dates[to] ?? "").slice(0, 10);
  // Three labels over a phone's plot have no room for a day each: the month is
  // what tells them apart, so long as the window is wider than a month.
  const axisLabel = labeller(lang, intraday, mobile && n > 40, manyDays);
  // A 390px screen fits about three date labels; more of them overlap into an
  // unreadable smear. Wider, as many as the plot has room for.
  const axisLabels = mobile
    ? 3
    : Math.max(2, Math.min(7, Math.floor(plotWidth(box) / LABEL_SLOT)));

  /** Which bar a pointer at `x` is over. Clamped: a drag off the edge means the edge. */
  const indexAt = (x: number) =>
    Math.max(from, Math.min(to, from + Math.floor((x - box.left) / band)));

  // A fill is a 16px disc over a bar a pixel or two wide: pointing at the
  // disc has to read the fill, not whichever bar is under its edge.
  const markerAt = (x: number) => {
    let best: number | null = null;
    for (const fill of fills) {
      if (fill.index < from || fill.index > to) continue;
      const gap = Math.abs(xOf(fill.index) - x);
      if (gap <= SNAP && (best === null || gap < Math.abs(xOf(best) - x))) {
        best = fill.index;
      }
    }
    return best ?? indexAt(x);
  };

  const zoomTo = (picked: { a: number; b: number }) => {
    setZoom({ from: picked.a, to: picked.b });
    setDrag(null);
    setSpan(null);
    setPick(null);
    setHover(null);
  };

  // Letting go of a drag ends the measure and nothing else: the chart stays on
  // the range the pills picked. A zoom that followed every release threw away
  // the view the reader came to measure inside of.
  const finish = () => setDrag(null);

  const reset = () => {
    setZoom(null);
    setDrag(null);
    setPick(null);
  };

  // The line takes the sign of the move it shows, first close to last in the
  // window on screen: the range's change, or the zoomed slice's, the same
  // figure the header or the readout prints beside it. Flat reads as up.
  const whole = moveBetween(close, from, to);
  const falling = whole !== null && whole.pct < 0;
  const lineColor = falling ? colors.candleDown : colors.candleUp;

  const overlays = (
    [
      ["SMA20", colors.smaFast, t("ticker.sma20_label")],
      ["SMA50", colors.smaSlow, "SMA50"],
      ["SMA200", smaLong, "SMA200"],
    ] as [Overlay, string, string][]
  ).filter(([key]) => shown.includes(key));
  // Those with a value in view stay in the legend even when switched off, so
  // the reader can switch them back on.
  const present = overlays.filter(([key]) =>
    bars.series[key]?.slice(from, to + 1).some((value) => value !== null),
  );
  const drawn = present.filter(([key]) => !hidden.has(key));
  // The RSI keeps its own 0–100 scale in a strip under the price: laid over
  // the price it would wreck the axis the averages share.
  const rsiValues = rsi ? (bars.series.RSI14 ?? NONE) : NONE;
  const rsiPresent = rsiValues
    .slice(from, to + 1)
    .some((value) => typeof value === "number");
  const rsiOn = rsiPresent && !hidden.has("RSI");
  const rsiColor = colors.brandAccent;

  const legend = [
    { label: t("ticker.price"), color: candles ? colors.candleUp : lineColor },
    ...present.map(([key, color, name]) => ({ key, label: name, color })),
    ...(rsiPresent
      ? [{ key: "RSI", label: t("ticker.rsi_label"), color: rsiColor }]
      : []),
    ...(placed.some((fill) => fillLayer(fill.trade) === "buys")
      ? [
          {
            key: "buys",
            label: t("ticker.my_buys"),
            color: colors.candleUp,
            mark: "dot" as const,
          },
        ]
      : []),
    ...(placed.some((fill) => fillLayer(fill.trade) === "rewards")
      ? [
          {
            key: "rewards",
            label: t("ticker.my_rewards"),
            color: colors.brandAccent,
            mark: "dot" as const,
          },
        ]
      : []),
    ...(placed.some((fill) => fill.trade.action === "sell")
      ? [
          {
            key: "sells",
            label: t("ticker.my_sells"),
            color: colors.candleDown,
            mark: "dot" as const,
          },
        ]
      : []),
    // One entry per kind actually drawn, and each in the colour its verticals
    // are stroked with: a dividend marked "Results" is a worse legend than no
    // legend, and the two are drawn in different colours for that reason.
    ...([...marks.kinds.values()].includes("dividend")
      ? [
          {
            key: "dividend",
            label: t("ticker.ev_dividends"),
            color: markColor("dividend"),
            mark: "diamond" as const,
          },
        ]
      : []),
    // The date of the report still to come rides on this entry rather than on
    // the plot: at the edge it would sit on the last report's marker.
    ...([...marks.kinds.values()].includes("results") || upcomingResults
      ? [
          {
            key: "results",
            label: upcomingResults
              ? t("ticker.next_results_edge", {
                  date: labeller(lang, false, false)(upcomingResults),
                })
              : t("ticker.ev_results"),
            color: markColor("results"),
            mark: "diamond" as const,
          },
        ]
      : []),
    ...([...marks.kinds.values()].includes("cycle")
      ? [
          {
            key: "cycle",
            label: t("ticker.ev_cycle"),
            color: markColor("cycle"),
            mark: "diamond" as const,
          },
        ]
      : []),
  ];

  const picked =
    mobile && zoomable(pick) && pick ? moveBetween(close, pick.a, pick.b) : null;
  // With nothing pointed at, the desktop strip reads the window's last bar, so
  // the space it keeps is never blank; a phone's hero already prints that price.
  const lastAt = whole?.z ?? null;
  const pointed = measure ? spanTip(measure) : hover === null ? null : tooltip(hover);
  const tip = pointed ?? (mobile || lastAt === null ? null : tooltip(lastAt));
  // A mouse on the plot reads its bar in a card beside the pointer, below it or
  // above when the pointer is in the lower half. The strip keeps the window's
  // last bar while the card is up, so its room is never blank and nothing
  // jumps. A phone keeps the strip for the pointed bar.
  const floatAt =
    !mobile && !measure && hover !== null && aim !== null && pointed
      ? {
          x: xOf(hover),
          title: pointed.title,
          lines: pointed.lines,
          up: aim > box.height / 2,
          top: `calc(var(--tk-readout, 44px) + ${Math.round(aim + (aim > box.height / 2 ? 0 : 12))}px)`,
        }
      : null;
  const strip = heading
    ? tip?.more
      ? tip
      : null
    : floatAt && lastAt !== null
      ? tooltip(lastAt)
      : tip;
  const tipX = measure
    ? (xOf(measure.a) + xOf(measure.z)) / 2
    : xOf(hover ?? lastAt ?? 0);

  // What the chart says to a screen reader before anything is pointed at:
  // the window's move and its extremes, as the headline above it does. The
  // move is the one the line is coloured by, so the sign never rests on the
  // colour alone.
  const ends = close.slice(from, to + 1).filter((v): v is number => v != null);
  const label = whole
    ? t("ticker.price_summary", {
        start: `${hoverTitle(bars.dates[whole.a] ?? "", intraday)} ${money(whole.start, { digits: 2 }) ?? DASH}`,
        end: `${hoverTitle(bars.dates[whole.z] ?? "", intraday)} ${money(whole.end, { digits: 2 }) ?? DASH}`,
        pct:
          percent(whole.pct / 100, { digits: 2, signed: "always", tight: true }) ??
          DASH,
        lo: money(Math.min(...ends), { digits: 2 }) ?? DASH,
        hi: money(Math.max(...ends), { digits: 2 }) ?? DASH,
      })
    : t("ticker.price");
  const digits = tickDigits(range.lo, range.hi);

  /**
   * The hover box for one bar, row for row and in trace order: the price (and
   * open/high/low on candles), SMA20, SMA50, SMA200 where they have a value,
   * the fills on that bar, then its dividend and results diamonds. See
   * `hover.ts` for what each row says.
   */
  function tooltip(index: number): { title: string; lines: TipLine[]; more: boolean } {
    const priceSwatch = candles ? colors.candleUp : lineColor;
    const lines: TipLine[] = priceRows(
      {
        close: close[index] ?? null,
        prev: index > 0 ? (close[index - 1] ?? null) : null,
        ohlc: candles
          ? {
              open: open[index] ?? null,
              high: high[index] ?? null,
              low: low[index] ?? null,
            }
          : null,
        swatch: priceSwatch,
      },
      t,
    );
    // Against the sessions before it only on daily bars: twenty half-hours
    // mix the open's rush with lunch, so an intraday bar gets its count alone.
    const traded = volumeRow(
      volume[index] ?? null,
      daily ? volumeAverage(volume, index) : null,
      t,
    );
    if (traded) lines.push(traded);
    const averages: TipLine[] = [];
    for (const [key, color, name] of overlays) {
      const value = averageRow(name, bars.series[key]?.[index] ?? null, color);
      if (value) averages.push(value);
    }
    const momentum = rsiOn ? rsiRow(rsiValues[index], rsiColor, t) : null;
    if (momentum) averages.push(momentum);
    // On a phone the reading is a strip, and the averages are the rows the
    // legend's lines already tell: the fills and events go ahead of them.
    if (!mobile) lines.push(...averages);
    const plain = lines.length;
    // The return on a buy is to the range's LAST close, whatever window is
    // zoomed — the same figure the price metric prints.
    const lastClose = latest(close);
    for (const fill of fills.filter((one) => one.index === index)) {
      lines.push(
        ...fillRows(
          fill.trade,
          {
            last: lastClose,
            avgCost,
            swatch: fill.trade.reward
              ? colors.brandAccent
              : fill.trade.action === "buy"
                ? colors.candleUp
                : colors.candleDown,
          },
          t,
        ),
      );
    }
    const kind = kindAt(index);
    if (kind) {
      lines.push(...eventRows(marks.lines.get(index) ?? [], markColor(kind)));
    }
    const more = lines.length > plain;
    if (mobile) lines.push(...averages);
    return { title: hoverTitle(bars.dates[index] ?? "", intraday), lines, more };
  }

  /** What moved between two bars: both closes, the change, how many sessions. */
  function spanTip(move: Move): {
    title: string;
    lines: TipLine[];
    more: boolean;
  } {
    // A coin under a unit needs the decimals a share price does not.
    const digits = Math.abs(move.start) < 1 ? 4 : 2;
    const delta = move.end - move.start;
    const tone = delta > 0 ? "up" : delta < 0 ? "down" : undefined;
    const length = spanLength(bars.dates, bars.interval, move.a, move.z, t);
    const title = `${hoverTitle(bars.dates[move.a] ?? "", intraday)} → ${hoverTitle(
      bars.dates[move.z] ?? "",
      intraday,
    )}`;
    return {
      title,
      more: false,
      // The change first: on a phone the reading is one strip, and what does
      // not fit its width is cut from the end.
      lines: [
        {
          text: `${decimal(delta, { digits: digits, signed: "always" }) ?? DASH} ${percent(move.pct / 100, { digits: 2, signed: "always", tight: true }) ?? DASH}`,
          parts: [
            { text: `${t("ticker.span_change")} `, tone: "dim" },
            {
              text: `${decimal(delta, { digits: digits, signed: "always" }) ?? DASH} ${percent(move.pct / 100, { digits: 2, signed: "always", tight: true }) ?? DASH}`,
              bold: true,
              tone,
            },
          ],
        },
        {
          text: `${money(move.start, { digits: digits }) ?? DASH} → ${money(move.end, { digits: digits }) ?? DASH}`,
          parts: [
            { text: `${t("ticker.price")} `, tone: "dim" },
            {
              text: `${money(move.start, { digits: digits }) ?? DASH} → ${money(move.end, { digits: digits }) ?? DASH}`,
            },
          ],
        },
        {
          text: length,
          parts: [{ text: length, tone: "dim" }],
        },
      ],
    };
  }

  /**
   * The moving averages: context for the price, never its equal. Thin and
   * translucent (`.tk-avg`), drawn up when their legend entry is pointed at
   * while the others fade.
   */
  const averages = drawn.map(([key, color]) => {
    const runs = averageRuns.get(key);
    if (!runs) return null;
    const state = focus === null ? "" : focus === key ? " tk-avg-on" : " tk-avg-off";
    return runs.map(({ head, points }) => (
      <polyline
        key={`${key}-${head}`}
        className={`tk-line tk-avg${state}`}
        points={points}
        stroke={color}
        strokeWidth={LINE.overlay}
      />
    ));
  });

  return (
    <div
      className={
        heading ? "tk-plot tk-plot-strip tk-plot-hero" : "tk-plot tk-plot-strip"
      }
      ref={wrap}
      // Escape backs out one step: a drag in progress, else the zoom. A click
      // focuses the plot, so the key reaches here after any mouse gesture.
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        if (drag) setDrag(null);
        else if (zoom) reset();
      }}
    >
      <Chart
        frame={box}
        label={label}
        className="tk-price"
        walk={{
          at: hover === null ? null : hover - from,
          last: to - from,
          set: (index) => {
            setAim(null);
            setHover(index === null ? null : from + index);
          },
        }}
        readout={pointed ? spoken(pointed.title, pointed.lines) : null}
        onPointer={(x, y) => {
          setHover(markerAt(x));
          setAim(y);
          setDrag((now) => now && { from: now.from, to: indexAt(x) });
        }}
        onLeave={() => {
          setHover(null);
          setAim(null);
          setDrag(null);
          setSpan(null);
        }}
        onSpan={(pair) => {
          if (pair) learn();
          const next = pair && {
            a: indexAt(Math.min(pair[0], pair[1])),
            b: indexAt(Math.max(pair[0], pair[1])),
          };
          setSpan(next);
          // A fresh single touch on the plot (null) puts the offer away too.
          if (mobile) setPick(zoomable(next) ? next : null);
        }}
        // A phone pins the window: a finger drag has to scroll the page.
        onDown={
          mobile ? undefined : (x) => setDrag({ from: indexAt(x), to: indexAt(x) })
        }
        onUp={mobile ? undefined : finish}
        onDouble={mobile ? undefined : reset}
      >
        <YGrid
          frame={box}
          lo={range.lo}
          hi={range.hi}
          format={(v) => money(v, { digits: digits }) ?? DASH}
          inside={mobile}
        />

        {/* Where the window began: a dashed rule at the first price in it, so
            "up" or "down over this range" is read off the line against the
            rule rather than computed. Its value goes in the gutter, unless a
            gridline label already sits there (or the labels are inside the
            plot, a phone). */}
        {(() => {
          let first: number | null = null;
          for (let i = from; i <= to && first === null; i += 1)
            first = close[i] ?? null;
          if (first === null) return null;
          const at = y(first);
          if (at < box.top || at > box.height - box.bottom) return null;
          const crowded = ticks(range.lo, range.hi, 4).some(
            (v) => Math.abs(y(v) - at) < 13,
          );
          const text = money(first, { digits: digits }) ?? DASH;
          return (
            <g className="tk-open">
              <title>{t("ticker.range_start")}</title>
              <line x1={box.left} x2={box.width - box.right} y1={at} y2={at} />
              {mobile || crowded ? null : (
                <text x={box.left - 8} y={at + 4} textAnchor="end">
                  {text}
                </text>
              )}
            </g>
          );
        })()}

        {/* The marks fade back in when the window changes — a new range or
            a zoom — instead of the whole shape swapping in one frame. */}
        <g className="ag-redraw" key={`${bars.dates[0]}-${n}-${from}-${to}`}>
          {/* Corporate events: a quiet dotted vertical, the kind's letter on top
            in its colour ("d" dividend, "r" results), and a small diamond over
            the bar's high whose row in the tooltip says what it was. On weekly
            or monthly bars only the diamond: forty years of quarterly dividends
            is a vertical every third candle, a curtain over the chart rather
            than a marker — and so are five years of dailies (`long`). */}
          {visibleMarks
            .filter(([index]) => index >= from && index <= to)
            .map(([index, kind]) => {
              const color = markColor(kind);
              const cx = xOf(index);
              const cy = y(diamondY(index));
              return (
                <g key={`ev-${index}`}>
                  <title>
                    {kind === "dividend"
                      ? t("ticker.ev_dividend_one")
                      : kind === "results"
                        ? t("ticker.ev_result_one")
                        : (marks.tags.get(index) ?? "")}
                  </title>
                  {/* A coin has a handful of cycle events in its whole life, so
                    they keep their vertical on weekly bars too — the long
                    ranges are where a halving is worth seeing. */}
                  {((daily || intraday) && !long) || kind === "cycle" ? (
                    <>
                      <line
                        className="tk-event"
                        x1={cx}
                        x2={cx}
                        y1={box.top}
                        y2={box.height - box.bottom}
                        stroke={colors.eventLine}
                      />
                      {kind === "cycle" ? (
                        <text
                          className="tk-event-tag"
                          x={cx}
                          y={box.top - 2}
                          textAnchor="middle"
                          fill={color}
                        >
                          {marks.tags.get(index) ?? ""}
                        </text>
                      ) : kind === "dividend" ? (
                        // A coin: the payout.
                        <g className="tk-event-icon" aria-hidden="true">
                          <circle
                            cx={cx}
                            cy={box.top - 6}
                            r={4}
                            fill="none"
                            stroke={color}
                            strokeWidth={1.5}
                          />
                          <circle cx={cx} cy={box.top - 6} r={1.4} fill={color} />
                        </g>
                      ) : (
                        // Three bars: the earnings report.
                        <g className="tk-event-icon" aria-hidden="true" fill={color}>
                          <rect x={cx - 4.5} y={box.top - 6} width={2.5} height={5} />
                          <rect x={cx - 1.25} y={box.top - 10} width={2.5} height={9} />
                          <rect x={cx + 2} y={box.top - 8} width={2.5} height={7} />
                        </g>
                      )}
                    </>
                  ) : null}
                  <path
                    d={`M ${cx} ${cy - 4} L ${cx + 4} ${cy} L ${cx} ${cy + 4} L ${cx - 4} ${cy} Z`}
                    fill={color}
                    stroke={colors.surfacePage}
                    strokeWidth={1}
                  />
                </g>
              );
            })}

          {candles ? (
            <g>{candleMarks}</g>
          ) : (
            <g>
              {/* The area fades from the line's colour at 14% under its
                peak to nothing at the floor: a tint that says which side of
                the line is "below", not a second mark competing with it. The
                averages run through it. */}
              <defs>
                <linearGradient id={fadeId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor={lineColor} stopOpacity={AREA.top} />
                  <stop offset="1" stopColor={lineColor} stopOpacity={AREA.bottom} />
                </linearGradient>
              </defs>
              <path d={area} fill={`url(#${fadeId})`} stroke="none" />
              {/* The averages are context for the price, so they go under
                it: drawn last, they crossed over the line they annotate. */}
              {averages}
              {traces.map(({ head, points }) => (
                <polyline
                  key={`p-${head}`}
                  className="tk-line"
                  points={points}
                  stroke={lineColor}
                  strokeWidth={band < DENSE_BAND ? LINE.secondary : LINE.primary}
                />
              ))}
              {/* Where the price is now, the one point the eye looks for. */}
              {lastAt !== null ? (
                <circle
                  className="tk-last"
                  cx={xOf(lastAt)}
                  cy={y(close[lastAt] as number)}
                  r={DOT.r}
                  fill={lineColor}
                  stroke={colors.surfaceCard}
                  strokeWidth={DOT.ring}
                />
              ) : null}
            </g>
          )}

          {/* Over candles the averages stay on top: a 1px line under a solid
            body is a line that is not there. */}
          {candles ? averages : null}

          {/* The reader's own fills, drawn last in the plot so nothing
            covers them: what they bought and sold is what this chart is
            read for, above any average. */}
          {fills
            .filter((fill) => fill.index >= from && fill.index <= to)
            .map((fill, at) =>
              // A reward is a dot: a staking book gets one a week or a day,
              // and full marks would bury the buys the reader chose to make.
              fill.trade.reward ? (
                <circle
                  key={`f-${fill.index}-${at}`}
                  aria-hidden="true"
                  cx={xOf(fill.index)}
                  cy={y(fill.trade.price)}
                  r={hover === fill.index ? 4.5 : 2.5}
                  fill={colors.brandAccent}
                />
              ) : (
                <FillMark
                  key={`f-${fill.index}-${at}`}
                  x={xOf(fill.index)}
                  y={y(fill.trade.price)}
                  color={
                    fill.trade.action === "buy" ? colors.candleUp : colors.candleDown
                  }
                  ring={colors.surfacePage}
                  active={hover === fill.index}
                />
              ),
            )}
        </g>

        {/* The lines' names at their right ends: three averages in three hues
            are otherwise told apart by matching colours to the legend. */}
        <EndLabels
          frame={box}
          items={drawn.flatMap(([key, color]) => {
            const end = latest(bars.series[key]?.slice(from, to + 1));
            return end === null ? [] : [{ y: y(end), text: key.slice(3), color }];
          })}
        />

        {/* The stretch being dragged out or measured, with an edge at each
            end. */}
        {(() => {
          const shown = dragged ?? span;
          if (!shown) return null;
          return (
            <g className={`tk-span${dragged ? " tk-brush" : ""}`}>
              {shown.b > shown.a ? (
                <rect
                  x={xOf(shown.a)}
                  y={box.top}
                  width={xOf(shown.b) - xOf(shown.a)}
                  height={plotHeight(box)}
                />
              ) : null}
              <line
                x1={xOf(shown.a)}
                x2={xOf(shown.a)}
                y1={box.top}
                y2={box.height - box.bottom}
              />
              <line
                x1={xOf(shown.b)}
                x2={xOf(shown.b)}
                y1={box.top}
                y2={box.height - box.bottom}
              />
            </g>
          );
        })()}

        {hover !== null && !measure ? (
          <line
            className="ag-cross ag-cross-area"
            x1={xOf(hover)}
            x2={xOf(hover)}
            y1={box.top}
            y2={box.height - box.bottom}
          />
        ) : null}

        {nextResults ? (
          <g className="tk-next-results" aria-hidden="true">
            <title>{t("ticker.next_results_edge", { date: nextResults })}</title>
            <g fill={markColor("results")}>
              <rect
                x={box.width - box.right - 8.5}
                y={box.top - 6}
                width={2.5}
                height={5}
              />
              <rect
                x={box.width - box.right - 5.25}
                y={box.top - 10}
                width={2.5}
                height={9}
              />
              <rect
                x={box.width - box.right - 2}
                y={box.top - 8}
                width={2.5}
                height={7}
              />
            </g>
          </g>
        ) : null}

        {/* Three labels on a phone, where more of them smear together. */}
        <g className="tk-xlabels">
          {Array.from({ length: axisLabels }, (_, slot) => {
            const index =
              from + Math.round(((to - from) * slot) / Math.max(1, axisLabels - 1));
            const stamp = bars.dates[index];
            if (stamp === undefined) return null;
            return (
              <text
                key={`x-${index}`}
                // The end labels hang inward: centred on the plot's edge, a
                // date's outer half would be cut by the card.
                x={
                  slot === 0
                    ? box.left
                    : slot === axisLabels - 1
                      ? box.width - box.right
                      : xOf(index)
                }
                y={box.height - 6}
                textAnchor={
                  slot === 0 ? "start" : slot === axisLabels - 1 ? "end" : "middle"
                }
              >
                {axisLabel(stamp)}
              </text>
            );
          })}
        </g>
        <YLabels
          frame={box}
          lo={range.lo}
          hi={range.hi}
          format={(v) => money(v, { digits: digits }) ?? DASH}
          inside={mobile}
        />
      </Chart>

      {rsiOn ? (
        <RsiStrip
          values={rsiValues}
          from={from}
          to={to}
          xOf={xOf}
          price={box}
          height={mobile ? RSI_PHONE_HEIGHT : RSI_HEIGHT}
          inside={mobile}
          at={measure ? null : hover}
          onPointer={(x) => {
            setAim(null);
            setHover(indexAt(x));
          }}
          onLeave={() => {
            setAim(null);
            setHover(null);
          }}
          color={rsiColor}
          t={t}
        />
      ) : null}

      {strip ? (
        <Tooltip
          frame={box}
          x={tipX}
          title={strip.title}
          lines={strip.lines}
          more={strip.more}
        />
      ) : null}

      {floatAt ? (
        <Tooltip
          frame={box}
          x={floatAt.x}
          title={floatAt.title}
          lines={floatAt.lines}
          float={{ top: floatAt.top, up: floatAt.up }}
        />
      ) : null}

      {controls}
      <div className="tk-chart-foot">
        <Legend
          items={legend}
          onToggle={toggle}
          hidden={hidden}
          onFocus={(key) =>
            setFocus(key && overlays.some(([one]) => one === key) ? key : null)
          }
        />
        {/* A zoomed window says so, with its change and the way back: the
            range control above still reads the range it came from. On a
            phone, a stretch two fingers measured offers the zoom a mouse
            gets by dragging. */}
        {(() => {
          // A zoom's own change is the price figure's note now (`onWindow`):
          // here only the way back, and on a phone the stretch on offer.
          const move = picked ?? (zoom && !onWindow ? whole : null);
          if (!move && !zoom) return null;
          return (
            <p className="tk-zoom">
              {move ? (
                <span className={`tk-is-${move.pct >= 0 ? "green" : "red"}`}>
                  {t("ticker.range_change", {
                    pct: `${decimal(move.pct, { digits: 2, signed: "always" }) ?? DASH}%`,
                    start: dateLabel(bars.dates[move.a] ?? ""),
                    end: dateLabel(bars.dates[move.z] ?? ""),
                  })}
                </span>
              ) : null}
              {picked && pick ? (
                <button
                  type="button"
                  className="ag-btn tk-zoom-reset tk-zoom-in"
                  onClick={() => zoomTo(pick)}
                >
                  {t("ticker.zoom_in")}
                </button>
              ) : null}
              {zoom ? (
                <button type="button" className="ag-btn tk-zoom-reset" onClick={reset}>
                  {t("ticker.zoom_reset")}
                </button>
              ) : null}
            </p>
          );
        })()}
      </div>
      {/* How to zoom and measure, for the input this device has — until the
          reader has measured once. */}
      {learned ? null : (
        <p className="tk-hint">
          <span className="tk-hint-touch">{t("ticker.span_hint_touch")}</span>
          <span className="tk-hint-mouse">{t("ticker.span_hint_mouse")}</span>
        </p>
      )}
    </div>
  );
}

/**
 * The RSI (14) under the price, on the price chart's x axis so a bar reads
 * straight down: a 0–100 line between dashed 30 and 70 levels, its name and
 * value (the pointed bar's, else the window's last) at the top left. Out of
 * the 30–70 band the value is coloured and its zone spelled out — stretched
 * low green, stretched high red — so the colour never carries it alone.
 * Context for the price, not a call.
 */
function RsiStrip({
  values,
  from,
  to,
  xOf,
  price,
  height,
  inside,
  at,
  onPointer,
  onLeave,
  color,
  t,
}: {
  values: (number | null)[];
  from: number;
  to: number;
  /** The price chart's own bar-to-x, so both plots share one axis. */
  xOf: (index: number) => number;
  /** The price chart's frame: same width and side insets. */
  price: Frame;
  height: number;
  /** A phone: the level labels go inside the plot, as the price's do. */
  inside: boolean;
  /** The bar being pointed at on either plot. */
  at: number | null;
  onPointer: (x: number) => void;
  onLeave: () => void;
  color: string;
  t: Translate;
}) {
  const colors = palette();
  const f = frame({
    width: price.width,
    height,
    left: price.left,
    right: price.right,
    top: 18,
    bottom: 4,
  });
  const y = scale(0, 100, f.height - f.bottom, f.top);
  const runs = segments(values, from, to).map((run) =>
    run.map((index) => `${xOf(index)},${y(values[index] as number)}`).join(" "),
  );
  const pointed = at === null ? null : (values[at] ?? null);
  const value = pointed ?? latest(values.slice(from, to + 1));
  const band = value === null ? null : rsiBand(value);
  const tone =
    band === "oversold"
      ? colors.candleUp
      : band === "overbought"
        ? colors.candleDown
        : colors.textPrimary;
  const zone =
    band === "oversold"
      ? t("ticker.rsi_oversold")
      : band === "overbought"
        ? t("ticker.rsi_overbought")
        : t("ticker.rsi_neutral");
  const reading = value === null ? DASH : decimal(value, { digits: 1 });
  return (
    <svg
      className="tk-svg tk-rsi"
      viewBox={`0 0 ${f.width} ${f.height}`}
      role="img"
      aria-label={t("ticker.rsi_summary", { value: reading, zone })}
      onPointerMove={(event) => {
        if (event.pointerType === "touch") return;
        const box = event.currentTarget.getBoundingClientRect();
        if (box.width === 0) return;
        onPointer((event.clientX - box.left) / (box.width / f.width));
      }}
      onPointerLeave={(event) => {
        if (event.pointerType !== "touch") onLeave();
      }}
    >
      <g className="tk-grid">
        {[70, 30].map((level) => (
          <line
            key={level}
            className="tk-rsi-level"
            x1={f.left}
            x2={f.width - f.right}
            y1={y(level)}
            y2={y(level)}
          />
        ))}
      </g>
      {runs.map((points, index) => (
        <polyline
          key={`rsi-${index}`}
          className="tk-line"
          points={points}
          stroke={color}
          strokeWidth={LINE.secondary}
        />
      ))}
      {/* After the line, so their halo keeps them legible where it crosses.
          On a phone, inside at the left as the price's labels are: at the
          right they sat on the line's last value. */}
      <g className={inside ? "tk-grid tk-grid-in" : "tk-grid"}>
        {[70, 30].map((level) => (
          <text
            key={level}
            x={inside ? f.left : f.left - 8}
            y={inside ? y(level) - 3 : y(level) + 4}
            textAnchor={inside ? "start" : "end"}
          >
            {level}
          </text>
        ))}
      </g>
      {at !== null && at >= from && at <= to ? (
        <line
          className="ag-cross ag-cross-area"
          x1={xOf(at)}
          x2={xOf(at)}
          y1={f.top}
          y2={f.height - f.bottom}
        />
      ) : null}
      <text className="tk-rsi-name" x={f.left} y={12} aria-hidden="true">
        <tspan>{t("ticker.rsi_label")}</tspan>
        <tspan className="tk-rsi-value" dx={6} fill={tone}>
          {reading}
        </tspan>
        {band && band !== "neutral" ? (
          <tspan dx={6} fill={tone}>
            {zone}
          </tspan>
        ) : null}
      </text>
    </svg>
  );
}
