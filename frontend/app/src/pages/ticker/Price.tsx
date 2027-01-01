/**
 * The price block: the figures, the chart, and under it the range and chart
 * type that drive it — beside what they change, and within a thumb's reach.
 *
 * The range is state and the zoom window is a slice of the bars.
 *
 * The row beside the price answers a holder's questions in the order they are
 * asked: what the price did today and why (the price tile, and a results
 * line when a report landed this week); where that price sits (the year's
 * range, the P/E against its own average, the next results date — the kind's
 * cells, `layout.ts`); and what it does to the holding (value, gain and
 * weight, in the reader's own money). RSI and the averages stay on the chart,
 * where they can be read against the line rather than as two more figures.
 *
 * Every figure of the holding is priced at the same number the price tile
 * shows — off-session the quote, in session the last bar — so a pre-market
 * drop is not printed beside a value that still stands at last night's close.
 */

import { useState, type ReactNode } from "react";
import { calendarDay } from "../../shell/dates";
import { Loaded } from "../../shell/Layout";
import { useT } from "../../shell/i18n";
import { Glyph } from "../../ui/Glyph";
import { Count } from "../../ui/Count";
import { Fold } from "../../ui/Fold";
import { Segmented as Seg } from "../../ui/Segmented";
import type { Query } from "../../shell/useApi";
import { barsDayPct, earliest, latest, orElse, type Translate } from "./format";
import type { Mine } from "./Actions";
import { layout, type MetricId, type Shape } from "./layout";
import {
  PriceChart,
  PriceChartWait,
  type ChartRead,
  type ChartWindow,
} from "./PriceChart";
import { Bold, Card, Empty, Metric, Metrics, Segmented, useMobile } from "./ui";
import { EntryFit, marks, Yours } from "./Yours";
import {
  Chip,
  type ChipSpec,
  Kpi,
  KpiGrid,
  type Tone,
  bandTone,
  chipFor,
  KpiLabel,
} from "../../ui/Kpi";
import type {
  AssetStats,
  Bars,
  CycleEvent,
  EarningsEvent,
  Fund,
  Quote,
  TickerPosition,
  Trade,
  Trend,
  Valuation,
} from "./types";
import { num } from "../../shell/numbers";
import {
  DASH,
  decimal,
  isNum,
  money,
  percent,
  price,
  price as asPrice,
  shares,
} from "../../shell/format";

/**
 * The ranges the chart offers, in order: `analysis.history.PERIODS`. A listing
 * with decades behind it needs the decades — "Max" on a stock from 1962 is
 * sixty years squashed flat, the last ten a hook in the corner.
 */
const RANGES = [
  "1d",
  "1w",
  "1m",
  "3m",
  "6m",
  "1y",
  "2y",
  "5y",
  "10y",
  "20y",
  "max",
] as const;
export type Range = (typeof RANGES)[number];

/**
 * A phone's pick: eight pills. Seven are the most that fit one row at 360px
 * beside the chart toggle (10px padding, see ticker.css); the eighth scrolls
 * into view, as the pressed pill always does.
 * A range picked on a wider screen joins them, so the pressed pill is there.
 */
const PHONE_RANGES: readonly Range[] = [
  "1d",
  "1w",
  "3m",
  "6m",
  "1y",
  "2y",
  "5y",
  "max",
];

export function isRange(value: string): value is Range {
  return (RANGES as readonly string[]).includes(value);
}

/** How many days after a report its line still explains the price. */
const RESULTS_FRESH_DAYS = 7;

export function PriceSection({
  query,
  quote,
  events,
  position,
  range,
  offered,
  onRange,
  candles,
  onCandles,
  shape = layout(null),
  fund = null,
  stats = null,
  cycle = [],
  valuation = null,
  trend = null,
  ticker = "",
  mine = null,
  positionRoom = false,
}: {
  /** A desktop's position block is on its way: its room is held meanwhile. */
  positionRoom?: boolean;
  /**
   * The bars as a query rather than as data, because the controls do not wait
   * on them: a failed fetch clears only the figures and the chart, and the
   * range pills and the chart toggle stay, so a reader can pick another range
   * instead of facing a lone Retry.
   */
  query: Query<Bars | null>;
  quote: Quote | null;
  events: EarningsEvent[];
  /** Folded into the hero on a phone; into the price row on desktop. */
  position: TickerPosition | null;
  range: Range;
  /**
   * The ranges this listing's history fills, or null until the first bars
   * say. A stock listed last spring gets no "1Y": it would draw exactly what
   * "max" does, under a label that promises a whole year.
   */
  offered: readonly Range[] | null;
  onRange: (range: Range) => void;
  candles: boolean;
  onCandles: (candles: boolean) => void;
  /** What this kind of asset is read by: the cells, the averages, the toggle. */
  shape?: Shape;
  /** `/fund`'s answer — where a fund's figures beside the price come from. */
  fund?: Fund | null;
  /** `/crypto`'s answer — where a coin's all-time high and year come from. */
  stats?: AssetStats | null;
  /** A coin's dated cycle events, for the chart's verticals. */
  cycle?: CycleEvent[];
  /** `/valuation`'s answer, which the page fetches anyway: the P/E cell. */
  valuation?: Valuation | null;
  /** `/trend`'s answer: the trend cell. */
  trend?: Trend | null;
  /** The symbol, for the reader's own marks under the price. */
  ticker?: string;
  /** The reader's alerts and rules on it; null for a guest or until they load. */
  mine?: Mine | null;
}) {
  const t = useT();
  const mobile = useMobile();
  const bars = query.state === "loaded" ? query.data : null;
  // The stretch a drag zoomed the chart into, so the period figure reads what
  // the chart shows; null on the whole range.
  const [zoomed, setZoomed] = useState<ChartWindow | null>(null);
  // What a finger on a phone's chart points at, printed in the hero.
  const [read, setRead] = useState<ChartRead | null>(null);
  // No figures over bars that have nothing to show: the metric row clears
  // whenever the chart under it cannot draw.
  const drawable = Boolean(bars && bars.dates.length > 0);
  // Whether the bars trade through the day at all. A mutual fund prices once,
  // at its NAV, so open, high, low and close are one number and every candle
  // is a dash. Kept across a reload, so switching range does not flash the
  // toggle out and back.
  const [spread, setSpread] = useState(true);
  const spreadNow = bars && bars.dates.length > 0 ? intraday(bars) : spread;
  if (spreadNow !== spread) setSpread(spreadNow);
  const candlesOffered = shape.candles && spreadNow;
  // The quote's move when there is one; the bars' own otherwise, so a
  // throttled quote costs the page its live figure and not the day change.
  const dayPct = quote?.pct ?? barsDayPct(bars);
  const dim = quote?.market_open === false;

  const close = bars?.series.Close;
  const last = latest(close);
  const first = earliest(close);
  // One price for the whole page: the quote's, which the DCF, the targets, the
  // comps, the entry rules and the tab strip are all read at server-side
  // (`views.ticker.at_live`). The last bar stands in only when there is no
  // quote, and then the page is consistent on the last close instead.
  const live = isNum(quote?.price) ? quote.price : last;
  const today = isoToday();
  const cells = shape.metrics.map((id) =>
    cell(id, {
      bars,
      live,
      fund: fund?.is_fund ? fund : null,
      stats,
      quote,
      valuation,
      trend,
      events,
      today,
      t,
    }),
  );
  const extended = quote?.session === "pre" || quote?.session === "post";
  const sessionNote =
    extended && quote?.session ? t(`ticker.session_${quote.session}`) : "";

  // Change over the SELECTED range — or over the stretch the chart is zoomed
  // into, which is what the reader is looking at. `bars` is already trimmed
  // to the display window, so its first close is the period's start.
  const periodPct = zoomed
    ? zoomed.pct
    : last !== null && first !== null && first !== 0
      ? ((last - first) / first) * 100
      : null;
  // "+11% in Max" says nothing; the whole history reads as since inception.
  const periodLine =
    periodPct === null
      ? ""
      : zoomed
        ? t("ticker.range_change", {
            pct: `${decimal(periodPct, { digits: 2, signed: "always" }) ?? DASH}%`,
            start: zoomed.start,
            end: zoomed.end,
          })
        : range === "max"
          ? t("ticker.period_change_max", {
              pct: `${decimal(periodPct, { digits: 2, signed: "always" }) ?? DASH}%`,
            })
          : t("ticker.period_change", {
              pct: `${decimal(periodPct, { digits: 2, signed: "always" }) ?? DASH}%`,
              period: t(`ticker.period_${range}`),
            });
  const unit = shape.points ? t("ticker.points") : (quote?.currency ?? null);
  // An index is followed, not held: no position block even if a ledger row
  // somehow names one.
  const held = shape.holdable && position?.held ? position : null;
  // The price restated in the reader's own money, for a reader who does not
  // hold the name: a holder reads their euros on the value tile instead, and
  // the same conversion printed twice in one row is noise. Only set once
  // `/quote` found a currency other than the reader's own and a rate to
  // restate it at — a bare number here would read as the reader's money, and
  // a KRW close is not that. Never for an index: its level is points, and
  // points restated in euros are a number that is nobody's money.
  const approxMoney =
    !held && !shape.points && isNum(quote?.price_base)
      ? approx(quote.price_base, quote.base)
      : "";
  // What the day's move is measured from, when that is not just the session
  // before today's: a weekend, a holiday, a close weeks back after a halt.
  // Only for the quote's own move, not the bars' fallback.
  const sinceClose =
    quote?.ref_close_note && quote.ref_close && isNum(quote.pct)
      ? t("ticker.since_close", {
          date: calendarDay(
            quote.ref_close,
            undefined,
            quote.ref_close.slice(0, 4) !== today.slice(0, 4),
          ),
        })
      : "";
  const approxLine = [sinceClose, approxMoney].filter(Boolean).join(" · ");
  const tiles = held
    ? positionTiles(held, live, dayPct, dim, quote, shape.units, t)
    : [];
  // Why the price moved, when a report landed this week.
  const recent = recentResults(events, today);
  // A phone's holder reads the holding above the page's tabs (`HoldingStrip`),
  // so the hero under them carries the price and the chart's reading only.
  const stripped = mobile && tiles.length > 0;

  // The range and chart type sit under the chart they drive, and stay there
  // while it loads, fails or has nothing to draw.
  const controls = (
    <div className="tk-controls">
      <Segmented
        label={t("ticker.period")}
        options={RANGES.filter(
          (one) =>
            (!offered || offered.includes(one)) &&
            (!mobile || PHONE_RANGES.includes(one) || one === range),
        )}
        value={range}
        onChange={onRange}
        format={(one) => t(`ticker.period_${one}`)}
      />
      {/* A price that barely moves draws a candle as a hairline, and one
              priced once a day draws none: those get no toggle, not one that
              draws nothing. Two glyphs rather than two words, so it shares
              the ranges' row on a phone. */}
      {candlesOffered ? (
        <Seg
          className="tk-seg-icons"
          label={t("ticker.chart_type")}
          items={[
            {
              id: "line",
              label: <Glyph name="line_chart" size={18} />,
              name: t("ticker.chart_line"),
            },
            {
              id: "candles",
              label: <Glyph name="candles" size={18} />,
              name: t("ticker.chart_candles"),
            },
          ]}
          value={candles ? "candles" : "line"}
          onPick={(one) => onCandles(one === "candles")}
        />
      ) : null}
    </div>
  );

  // On a desktop the holding is a block of its own, ahead of the market's:
  // what the reader owns of it, with the marks they set on it, apart from the
  // price they are read against. A phone keeps it folded into the hero.
  const positionBlock =
    drawable && held && !mobile && tiles.length > 0 ? (
      <Card title={t("ticker.your_position")}>
        <Metrics>
          {tiles.map((one) => (
            <Kpi
              key={one.key}
              label={one.label}
              help={one.help}
              value={one.value}
              chip={one.chip}
              note={one.note}
              noteTone={one.noteTone}
            />
          ))}
        </Metrics>
        <LastBuy position={held} last={live} units={shape.units} t={t} />
        {mine && ticker ? (
          <Yours ticker={ticker} mine={mine} price={live} held entry />
        ) : null}
      </Card>
    ) : null;

  return (
    <>
      {positionBlock ??
        // Held, and the chart its figures arrive with is still on its way.
        (!mobile && (positionRoom || (held && query.state === "loading")) ? (
          <div className="ag-skeleton-row tk-position-wait" aria-hidden="true" />
        ) : null)}
      <Card>
        {!drawable ? (
          // The figure arrives with the bars: its room is held until then.
          query.state === "loading" ? (
            <div className="tk-hero-wait" aria-hidden="true">
              <span className="ag-skeleton-row" data-w="name" />
              <span className="ag-skeleton-row" data-w="label" />
            </div>
          ) : null
        ) : mobile ? (
          <Hero
            price={live}
            dayPct={dayPct}
            dim={dim}
            sessionNote={sessionNote}
            periodLine={periodLine}
            periodUp={periodPct !== null && periodPct >= 0}
            tiles={stripped ? [] : tiles}
            cells={cells}
            currency={unit}
            approxLine={approxLine}
            read={read}
          />
        ) : (
          // The price, the kind's cells, then the holding's three: the holding
          // sits in the price row, beside the price it is valued at, rather
          // than in a card further down.
          <>
            <Metrics>
              <Metric
                // Extended hours are named in the label, the way the page names
                // them: "Price · pre-market". A day move printed without that reads
                // as today's session when it is not.
                label={t("ticker.price") + (sessionNote ? ` · ${sessionNote}` : "")}
                value={
                  live === null
                    ? DASH
                    : `${price(live, { digits: 2 }) ?? DASH}${unit ? ` ${unit}` : ""}`
                }
                delta={dayPct}
                dim={dim}
                note={[periodLine, approxLine].filter(Boolean).join(" · ")}
                noteTone={periodPct === null ? null : periodPct >= 0 ? "green" : "red"}
              />
              {cells.map((one) => (
                <CellTile key={one.id} one={one} />
              ))}
            </Metrics>
            {recent ? <ResultsLine event={recent} t={t} /> : null}
          </>
        )}
        {/* A holder's marks go with the position block; a name not held keeps
          them under its price, where the levels they wait for are read. */}
        {drawable && mine && ticker && !(held && !mobile) ? (
          <Yours
            ticker={ticker}
            mine={mine}
            price={live}
            held={!!held}
            entry={!mobile}
          />
        ) : null}

        {query.state !== "loaded" ? (
          // Loading, failed or signed out: the chart's slot says so, and the
          // controls under it stay where they are.
          <>
            <Loaded query={query} skeleton={<PriceChartWait mobile={mobile} />}>
              {() => null}
            </Loaded>
            {controls}
          </>
        ) : bars && bars.dates.length === 0 ? (
          <>
            <Empty>{t("ticker.history_empty")}</Empty>
            {controls}
          </>
        ) : bars ? (
          <PriceChart
            bars={bars}
            events={events}
            cycle={cycle}
            // A closed position still marks its fills: where somebody got in
            // and out is the part of the chart that was theirs.
            trades={shape.holdable ? (position?.trades ?? []) : []}
            avgCost={held?.avg_cost_native ?? null}
            candles={candlesOffered && candles}
            overlays={shape.overlays}
            rsi={shape.rsi}
            markers={shape.markers}
            mobile={mobile}
            onWindow={setZoomed}
            onRead={mobile ? setRead : undefined}
            controls={controls}
            t={t}
          />
        ) : (
          controls
        )}

        {mobile ? (
          <LastBuy position={held} last={live} units={shape.units} t={t} />
        ) : null}
        {drawable && mobile ? (
          <Figures
            cells={cells}
            held={tiles.length > 0 && !stripped}
            recent={recent}
            entry={ticker && mine ? <EntryFit ticker={ticker} /> : null}
            t={t}
          />
        ) : null}
      </Card>
    </>
  );
}

/**
 * The card's footer: the most recent entry at a glance.
 *
 * Size @ price · date · return to the current price, with the blended average
 * beside it so a single lot can be read against the whole position. Only the
 * return is coloured — a whole line in green reads as a status, not a figure.
 */
function LastBuy({
  position,
  last,
  units,
  t,
}: {
  position: TickerPosition | null;
  /** The price the row above is valued at. */
  last: number | null;
  /** Count the holding in units — a coin — rather than shares. */
  units: boolean;
  t: Translate;
}) {
  // The latest-DATED priced buy, not the last in ledger order: an import
  // appends an older statement's rows.
  const latestBuy = (position?.trades ?? [])
    .filter((fill) => fill.action === "buy" && !fill.reward && fill.price)
    .reduce<Trade | undefined>(
      (best, fill) => (!best || fill.date > best.date ? fill : best),
      undefined,
    );
  if (!latestBuy || last === null) return null;
  const pct = latestBuy.price ? (last / latestBuy.price - 1) * 100 : null;
  const reading =
    pct === null ? DASH : `${decimal(pct, { digits: 2, signed: "always" }) ?? DASH}%`;
  const fields = {
    qty: shares(latestBuy.quantity) ?? DASH,
    price: price(latestBuy.price, { digits: 2 }) ?? DASH,
    date: latestBuy.date,
    pct: reading,
    last: price(last, { digits: 2 }) ?? DASH,
  };
  let line = units ? t("ticker.last_buy_units", fields) : t("ticker.last_buy", fields);
  if (position?.avg_cost_native) {
    line += t("ticker.last_buy_avg", {
      avg: price(position.avg_cost_native, { digits: 2 }) ?? DASH,
    });
  }
  const [head, ...tail] = line.split(reading);
  return (
    <p className="tk-note">
      <Bold text={head ?? ""} />
      <strong
        className={pct === null ? undefined : pct >= 0 ? "tk-is-green" : "tk-is-red"}
      >
        {reading}
      </strong>
      <Bold text={tail.join(reading)} />
    </p>
  );
}

/**
 * The phone summary: a price hero, then the holding as 2×2 tiles.
 *
 * The kind's other figures, the reports and the entry checklist wait in a
 * fold at the foot of the card (`Figures`): under the price on a phone they
 * pushed the chart a screen down for lines few read on every visit.
 *
 * Not a restyle of the desktop metric row — it is the layout the design
 * specifies for a 390px screen. The price and its day move on one line, what
 * frames them on a second; while a finger is on the chart, those two lines
 * read the bar it points at instead, so the reading sits where the eye
 * already is rather than in a strip the hand covers.
 */
function Hero({
  price,
  dayPct,
  dim,
  sessionNote,
  periodLine,
  periodUp,
  tiles,
  cells,
  currency,
  approxLine,
  read,
}: {
  price: number | null;
  dayPct: number | null;
  dim?: boolean;
  sessionNote: string;
  periodLine: string;
  periodUp: boolean;
  /** The holding's tiles; empty for a reader who does not hold the name. */
  tiles: Tile[];
  /** The kind's figures — the desktop row's cells, read as lines here. */
  cells: Cell[];
  /**
   * The listing's own quote currency — null for a coin pair or a bare guess —
   * or "pts" for an index.
   */
  currency: string | null;
  /** The price restated in the reader's own money; blank with nothing to show. */
  approxLine: string;
  /** The bar or stretch a finger is on, or null for the live figures. */
  read: ChartRead | null;
}) {
  const { range, lead } = heroCells(cells, tiles.length > 0);
  const shownPrice = read ? read.price : price;
  const shownPct = read ? read.pct : dayPct;

  return (
    <div className="tk-hero">
      <div>
        <div className="tk-hero-price">
          <span className="tk-hero-level">
            {shownPrice === null ? (
              DASH
            ) : read ? (
              (asPrice(shownPrice, { digits: 2 }) ?? DASH)
            ) : (
              <Count text={asPrice(shownPrice, { digits: 2 }) ?? DASH} tint />
            )}
          </span>
          {currency ? <span className="tk-hero-session">{currency}</span> : null}
          {shownPct !== null ? (
            <Chip
              chip={chipFor(
                shownPct,
                `${decimal(shownPct * 100, { digits: 2, signed: "always" }) ?? DASH}%`,
                !read && dim,
              )}
            />
          ) : null}
          {!read && sessionNote ? (
            <span className="tk-hero-session">{sessionNote}</span>
          ) : null}
        </div>
        {/* What frames the figure: the reader's own money (only when `/quote`
            converted the native close — a bare number would read as theirs)
            and the range's move. Under a finger, the day or the stretch. */}
        {read ? (
          <p className="tk-hero-meta">
            {[read.title, read.detail].filter(Boolean).join(" · ")}
          </p>
        ) : approxLine || periodLine ? (
          <p className="tk-hero-meta">
            {approxLine}
            {approxLine && periodLine ? " · " : null}
            {periodLine ? (
              <span className={`tk-is-${periodUp ? "green" : "red"}`}>
                {periodLine}
              </span>
            ) : null}
          </p>
        ) : null}
      </div>
      {range?.ends ? <RangeRow one={range} /> : null}
      {tiles.length > 0 ? (
        <KpiGrid>
          {tiles.map((one) => (
            <Kpi
              key={one.key}
              label={one.label}
              help={one.help}
              value={one.value}
              chip={one.chip}
              note={one.note}
              noteTone={one.noteTone}
            />
          ))}
          {lead ? <CellTile one={lead} /> : null}
        </KpiGrid>
      ) : null}
    </div>
  );
}

/**
 * How the phone hero spends the kind's cells: the year's range as its own row
 * with the meter; held, the first of the rest as the fourth of the 2×2, so a
 * holder's grid stays square. The next report and the others are left for
 * the fold, each a short line rather than one sentence nobody scans.
 */
function heroCells(cells: Cell[], held: boolean) {
  const shown = cells.filter((one) => one.value !== DASH);
  const range = shown.find((one) => one.id === "range_52w" && one.ends) ?? null;
  const results = shown.find((one) => one.id === "next_results") ?? null;
  const rest = shown.filter((one) => one !== range && one !== results);
  const lead = held ? (rest[0] ?? null) : null;
  return { range, lead, results, rest: rest.slice(lead ? 1 : 0) };
}

/** The phone card's foot: what the hero left out, folded until asked for. */
function Figures({
  cells,
  held,
  recent,
  entry,
  t,
}: {
  cells: Cell[];
  held: boolean;
  /** This week's report, when there was one. */
  recent: EarningsEvent | null;
  /** The entry checklist's line, or null for a reader without one. */
  entry: ReactNode;
  t: Translate;
}) {
  const { results, rest } = heroCells(cells, held);
  const line = rest.map(inline).join(" · ");
  if (!line && !results && !recent && !entry) return null;
  return (
    <Fold
      id="ticker-figures"
      head={<span className="tk-fold-head">{t("ticker.more_figures")}</span>}
    >
      {line ? <p className="tk-hero-trend">{line}</p> : null}
      {results ? <p className="tk-hero-trend">{inline(results)}</p> : null}
      {recent ? <ResultsLine event={recent} t={t} /> : null}
      {entry}
    </Fold>
  );
}

/**
 * "52w  105 ━━●━━━ 226  −34 % off the high": the year's range as one row, the
 * meter between its two ends, so where the price sits is seen rather than
 * worked out from two numbers.
 */
function RangeRow({ one }: { one: Cell }) {
  if (!one.ends) return null;
  return (
    <div className="tk-hero-range">
      <span className="tk-hero-range-label">{one.short ?? one.label}</span>
      <span className="tk-hero-range-end">{one.ends.low}</span>
      <RangeMeter at={one.ends.at} />
      <span className="tk-hero-range-end">{one.ends.high}</span>
      {one.note ? <span className="tk-hero-range-note">{one.note}</span> : null}
    </div>
  );
}

/**
 * The "≈ €12,345.67" (es "≈ 12.345,67 €") under the native price: the figure
 * in the reporting currency, its mark where the reader's language puts it.
 */
function approx(value: number, base: string | null | undefined): string {
  return `≈ ${price(value, { currency: base || undefined, digits: 2 }) ?? DASH}`;
}

/** "€12,345.67" / "12.345,67 €": an amount with its currency's mark. */
function inMoney(value: number, currency: string | null | undefined): string {
  return money(value, { currency: currency || undefined, digits: 2 }) ?? DASH;
}

/** "+€735.26" / "+735,26 €": a signed amount with its currency's mark. */
function signedMoney(value: number, currency: string | null | undefined): string {
  return (
    money(value, { currency: currency || undefined, digits: 2, signed: "always" }) ??
    DASH
  );
}

/** The local calendar day, as the API writes dates. */
export function isoToday(): string {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

/** Whole days from `from` to `to`, both "YYYY-MM-DD"; negative when `to` is earlier. */
function daysBetween(from: string, to: string): number {
  const a = Date.UTC(
    Number(from.slice(0, 4)),
    Number(from.slice(5, 7)) - 1,
    Number(from.slice(8, 10)),
  );
  const b = Date.UTC(
    Number(to.slice(0, 4)),
    Number(to.slice(5, 7)) - 1,
    Number(to.slice(8, 10)),
  );
  return Math.round((b - a) / 86_400_000);
}

/**
 * The report that explains this week's move, or null: the latest reported
 * event dated within `RESULTS_FRESH_DAYS` of today. Older than that it is
 * history the chart's markers already carry; a date still to come is the next
 * results cell's, not this line's.
 */
function recentResults(events: EarningsEvent[], today: string): EarningsEvent | null {
  let best: EarningsEvent | null = null;
  for (const one of events) {
    if (one.reported_eps === null || one.date > today) continue;
    if (daysBetween(one.date, today) > RESULTS_FRESH_DAYS) continue;
    if (!best || one.date > best.date) best = one;
  }
  return best;
}

/**
 * "**Results 21 Oct 2026**  EPS 3,83 vs 5,46 est. · −29,9 % surprise": the
 * reason for the week's move, under the tiles and above the chart. Only the
 * surprise is coloured, and it carries its sign and the word beside it, so
 * the colour is never the only thing saying which way it went.
 */
function ResultsLine({ event, t }: { event: EarningsEvent; t: Translate }) {
  const fields = {
    date: calendarDay(event.date),
    eps: price(event.reported_eps, { digits: 2 }) ?? DASH,
    est: price(event.eps_estimate, { digits: 2 }) ?? DASH,
  };
  const line = isNum(event.eps_estimate)
    ? t("ticker.results_recent", fields)
    : t("ticker.results_recent_bare", fields);
  const surprise = event.surprise_pct;
  return (
    <p className="tk-results">
      <Bold text={line} />
      {isNum(surprise) ? (
        <>
          {" · "}
          <strong className={surprise >= 0 ? "tk-is-green" : "tk-is-red"}>
            {decimal(surprise, { digits: 1, signed: "always" }) ?? DASH}%
          </strong>{" "}
          {t("ticker.hover_surprise")}
        </>
      ) : null}
    </p>
  );
}

/** One figure beside the price, whichever kind of asset asked for it. */
export type Cell = {
  id: MetricId;
  label: string;
  /** How the phone's one-line summary names it, when shorter than `label`. */
  short?: string;
  value: string;
  help?: string;
  note: string;
  tone: string | null;
  /** Anything drawn under the figure: the range meter. */
  extra?: ReactNode;
  /** The range's two ends and where the price sits between them, 0–1. */
  ends?: { low: string; high: string; at: number };
};

/** A cell as the app-wide tile. */
function CellTile({ one }: { one: Cell }) {
  return (
    <Kpi
      label={one.label}
      value={one.value}
      help={one.help}
      note={one.note}
      noteTone={one.tone ? bandTone(one.tone) : null}
    >
      {one.extra}
    </Kpi>
  );
}

/** "52w range 243 – 348 · −8,2 % off the high": a cell as a phrase of the phone's summary line. */
function inline(one: Cell): string {
  return [`${one.short ?? one.label} ${one.value}`, one.note]
    .filter(Boolean)
    .join(" · ");
}

/**
 * Where today's price sits between the year's low and high, as a track with
 * a dot. Decoration for a sighted reader: the cell's note says the same in
 * words ("−8,2 % off the high"), so the meter is hidden from a screen reader
 * rather than read out as an empty span.
 */
function RangeMeter({ at }: { at: number }) {
  return (
    <span className="tk-range" aria-hidden="true">
      <span className="tk-range-dot" style={{ left: `${at * 100}%` }} />
    </span>
  );
}

/**
 * Whether any bar's high and low differ — a candle with a body or a wick.
 * Bars priced once a day (a mutual fund's NAV) carry the same number in all
 * four columns, or no high and low at all.
 */
export function intraday(bars: Bars): boolean {
  const high = bars.series.High;
  const low = bars.series.Low;
  if (!high || !low) return false;
  return high.some((one, i) => {
    const under = low[i];
    return isNum(one) && isNum(under) && one > under;
  });
}

/**
 * The year's low and high, from whichever source has them: a coin's `/crypto`
 * stats, the quote's own row (Yahoo's, in the listing's currency), or the
 * bars on screen when they reach back a full year — a Finnhub quote has no
 * year, and a reader on the 5y range still gets the cell.
 */
function yearRange(
  quote: Quote | null,
  stats: AssetStats | null,
  bars: Bars | null,
): { low: number; high: number } | null {
  if (isNum(stats?.high_52w) && isNum(stats?.low_52w)) {
    return { low: stats.low_52w, high: stats.high_52w };
  }
  if (isNum(quote?.high_52w) && isNum(quote?.low_52w)) {
    return { low: quote.low_52w, high: quote.high_52w };
  }
  if (!bars || bars.dates.length < 2) return null;
  const lastDay = (bars.dates[bars.dates.length - 1] ?? "").slice(0, 10);
  const firstDay = (bars.dates[0] ?? "").slice(0, 10);
  if (!firstDay || !lastDay || daysBetween(firstDay, lastDay) < 365) return null;
  const since = daysBetween(firstDay, lastDay) - 365;
  let low = Infinity;
  let high = -Infinity;
  (bars.series.Close ?? []).forEach((one, i) => {
    if (!isNum(one)) return;
    const day = (bars.dates[i] ?? "").slice(0, 10);
    if (daysBetween(firstDay, day) < since) return;
    low = Math.min(low, one);
    high = Math.max(high, one);
  });
  return Number.isFinite(low) && Number.isFinite(high) ? { low, high } : null;
}

/** Which bank's rate a money-market fund is read against, in words. */
function bankLabel(t: Translate, bank: string | null): string {
  switch (bank) {
    case "ecb":
      return t("ticker.policy_ecb");
    case "fed":
      return t("ticker.policy_fed");
    default:
      return "";
  }
}

/**
 * The figure a cell id stands for, off the payloads the page already holds.
 *
 * A figure its feed has not answered yet — or does not have — prints a dash
 * in its cell rather than moving the row about: the layout is the kind's,
 * the data fills it in.
 */
export function cell(
  id: MetricId,
  {
    bars,
    live,
    fund,
    stats,
    quote,
    valuation,
    trend,
    events,
    today,
    t,
  }: {
    bars: Bars | null;
    /** The price the row is read at — the tile's, not always the last bar. */
    live: number | null;
    fund: Fund | null;
    stats: AssetStats | null;
    quote: Quote | null;
    valuation: Valuation | null;
    trend: Trend | null;
    events: EarningsEvent[];
    today: string;
    t: Translate;
  },
): Cell {
  switch (id) {
    case "range_52w": {
      const year = yearRange(quote, stats, bars);
      const label = t("ticker.range_52w");
      const help = t("ticker.range_52w_help");
      if (!year || live === null || year.high <= 0) {
        return { id, label, value: DASH, help, note: "", tone: null };
      }
      // A share over 100 reads whole — "243 – 348" — and a penny stock keeps
      // its cents: the range is a frame for the price, not a quote.
      const digits = year.high >= 100 ? 0 : 2;
      const span = year.high - year.low;
      const at = span > 0 ? Math.min(1, Math.max(0, (live - year.low) / span)) : 1;
      const offHigh = live / year.high - 1;
      const low = price(year.low, { digits: digits }) ?? DASH;
      const high = price(year.high, { digits: digits }) ?? DASH;
      return {
        id,
        label,
        value: `${low} – ${high}`,
        ends: { low, high, at },
        help,
        // Within half a tenth of the high is at it: a pre-market print a cent
        // over last year's intraday peak is not "+0,0 % off the high".
        note:
          offHigh >= -0.0005
            ? t("ticker.at_high")
            : t("ticker.off_high", {
                pct:
                  percent(offHigh, { digits: 1, signed: "always", tight: true }) ??
                  DASH,
              }),
        tone: null,
        extra: <RangeMeter at={at} />,
      };
    }
    case "trend": {
      const label = t("ticker.trend");
      const help = t("ticker.trend_help");
      // Under ~11 months of bars there is no 200-day average with a slope to
      // read: the cell says the history is short rather than guess a side.
      if (!trend?.state) {
        const short = trend !== null && trend.price !== null;
        return {
          id,
          label,
          value: DASH,
          help,
          note: short ? t("ticker.trend_short") : "",
          tone: null,
        };
      }
      // The distance from the high is the range cell's; this one adds what
      // the range cannot say: the year's momentum and the home index.
      const note = [
        isNum(trend.mom_12_1)
          ? t("ticker.trend_momentum", {
              pct:
                percent(trend.mom_12_1, { digits: 0, signed: "always", tight: true }) ??
                DASH,
            })
          : "",
        isNum(trend.rs_12m) && trend.bench_name
          ? t("ticker.trend_vs", {
              pct:
                percent(trend.rs_12m, { digits: 0, signed: "always", tight: true }) ??
                DASH,
              index: trend.bench_name,
            })
          : "",
      ]
        .filter(Boolean)
        .join(" · ");
      // The colour lands on the note, so it goes only where the momentum agrees
      // with the average: a coin back above a rising line after a crash reads
      // "up" with a -24 % year, and a green -24 % says the opposite of itself.
      const side = trend.state === "up" ? 1 : trend.state === "down" ? -1 : 0;
      const agrees = !isNum(trend.mom_12_1) || side * trend.mom_12_1 >= 0;
      return {
        id,
        label,
        value: t(`ticker.trend_${trend.state}`),
        help,
        note,
        // Spelled out in the figure as well, so the colour is never the only
        // carrier of which way it runs.
        tone: side && agrees ? (side > 0 ? "green" : "red") : null,
      };
    }
    case "pe": {
      const current = valuation?.current ?? null;
      // Five years is the frame the valuation card opens on; the first window
      // stands in for a company younger than that.
      const window =
        valuation?.windows.find((one) => one.window === "5y") ??
        valuation?.windows[0] ??
        null;
      const premium = window?.premium ?? null;
      const percentile = window?.percentile ?? null;
      const label = t("ticker.kpi_pe_current");
      const help = t("ticker.kpi_pe_current_help");
      if (current === null) {
        return { id, label, value: DASH, help, note: "", tone: null };
      }
      return {
        id,
        label,
        value: num(current, 1),
        help,
        // Against its own average when there is one; the grid's band when
        // the history is too short to have one.
        note:
          window && isNum(premium)
            ? t("ticker.pe_vs_avg", {
                pct:
                  percent(premium, { digits: 0, signed: "always", tight: true }) ??
                  DASH,
                rng: window.window,
              })
            : orElse(t, `ticker.verdict_${valuation?.current_verdict ?? ""}`, ""),
        // The same thresholds the valuation card bands on: the top fifth of
        // its own history is rich, the bottom fifth cheap, the rest unsaid.
        tone:
          percentile === null
            ? (valuation?.current_tone ?? null)
            : percentile >= 80
              ? "red"
              : percentile <= 20
                ? "green"
                : null,
      };
    }
    case "next_results": {
      const label = t("ticker.next_results");
      const help = t("ticker.next_results_help");
      let next: EarningsEvent | null = null;
      let lastReported: EarningsEvent | null = null;
      for (const one of events) {
        if (one.reported_eps === null && one.date >= today) {
          if (!next || one.date < next.date) next = one;
        } else if (one.reported_eps !== null) {
          if (!lastReported || one.date > lastReported.date) lastReported = one;
        }
      }
      if (!next) {
        return {
          id,
          label,
          value: DASH,
          help,
          note: lastReported
            ? t("ticker.last_results", { date: calendarDay(lastReported.date) })
            : "",
          tone: null,
        };
      }
      const days = daysBetween(today, next.date);
      return {
        id,
        label,
        value: calendarDay(next.date),
        help,
        note:
          days === 0
            ? t("ticker.results_today")
            : days === 1
              ? t("ticker.in_one_day")
              : t("ticker.in_days", { n: days }),
        tone: null,
      };
    }
    case "distribution":
      return {
        id,
        label: t("ticker.fund_yield"),
        value: percent(fund?.dividend_yield, { digits: 2, tight: true }) ?? DASH,
        help: t("ticker.fund_yield_help"),
        note: "",
        tone: null,
      };
    case "duration": {
      const years = fund?.bond_duration ?? null;
      return {
        id,
        label: t("ticker.fund_duration"),
        value: years === null ? DASH : t("ticker.years", { n: num(years, 1) }),
        help: t("ticker.fund_duration_help"),
        note: "",
        tone: null,
      };
    }
    case "cash_yield": {
      const cash = fund?.cash ?? null;
      // A pinned-NAV fund has no price to read: a year of payouts is its
      // figure, and the note says that is what it is.
      const paid = cash?.source === "distribution";
      const headline = paid ? (cash?.yield_1y ?? null) : (cash?.yield_3m ?? null);
      return {
        id,
        label: t("ticker.cash_yield"),
        value: percent(headline, { digits: 2, tight: true }) ?? DASH,
        help: t("ticker.cash_yield_help"),
        note: paid
          ? t("ticker.cash_yield_paid")
          : cash?.yield_1y !== null && cash?.yield_1y !== undefined
            ? t("ticker.cash_yield_1y", {
                pct: percent(cash.yield_1y, { digits: 2, tight: true }) ?? DASH,
              })
            : "",
        tone: null,
      };
    }
    case "policy": {
      const cash = fund?.cash ?? null;
      const policy = cash?.policy_rate ?? null;
      const earned =
        cash?.source === "distribution" ? cash.yield_1y : (cash?.yield_3m ?? null);
      // The gap is the fund's cost and its lag behind a rate move, in
      // percentage points — a shortfall is the normal reading, not an alarm.
      const gap =
        policy !== null && earned !== null && earned !== undefined
          ? t("ticker.policy_gap", {
              pp:
                decimal((earned - policy) * 100, { digits: 2, signed: "always" }) ??
                DASH,
            })
          : "";
      return {
        id,
        label: t("ticker.policy_rate"),
        value: percent(policy, { digits: 2, tight: true }) ?? DASH,
        help: t("ticker.policy_rate_help"),
        note: [bankLabel(t, cash?.bank ?? null), gap].filter(Boolean).join(" · "),
        tone: null,
      };
    }
    case "ter":
      return {
        id,
        label: t("ticker.fund_ter"),
        value: percent(fund?.expense_ratio, { digits: 2, tight: true }) ?? DASH,
        help: t("ticker.fund_ter_help"),
        note: "",
        tone: null,
      };
    case "premium":
      return {
        id,
        label: t("ticker.cef_premium"),
        value:
          percent(fund?.closed_end?.premium.value, {
            digits: 2,
            signed: "always",
            tight: true,
          }) ?? DASH,
        help: t("ticker.cef_premium_help"),
        note: "",
        tone: null,
      };
    case "cef_distribution":
      return {
        id,
        label: t("ticker.cef_distribution"),
        value:
          percent(fund?.closed_end?.distribution_rate.value, {
            digits: 2,
            tight: true,
          }) ?? DASH,
        help: t("ticker.cef_distribution_help"),
        note: "",
        tone: null,
      };
    case "ath_drawdown": {
      const peak = stats?.ath ?? null;
      // Measured against the price on the tile, not a night-old peak's own
      // price: a coin past last night's high is at its peak, never above it.
      const drop = live !== null && peak ? Math.min(0, live / peak - 1) : null;
      return {
        id,
        label: t("ticker.ath_label"),
        short: t("ticker.ath_short"),
        value:
          drop === null
            ? DASH
            : (percent(drop, { digits: 1, signed: "always", tight: true }) ?? DASH),
        help: t("ticker.ath_help"),
        // A peak read off a year of bars is not an all-time high, and the
        // cell says which one it is measured from.
        note:
          drop === null
            ? ""
            : stats?.ath_source === "52w"
              ? t("ticker.ath_52w")
              : stats?.ath_date
                ? t("ticker.ath_on", { date: stats.ath_date })
                : "",
        tone: null,
      };
    }
  }
}

/** "67 shares", or "0.0773 units" for a coin, which has no shares. */
function countNote(t: Translate, count: number, units: boolean): string {
  return units
    ? t("ticker.n_units", { n: shares(count) ?? DASH })
    : t("ticker.n_shares", { n: shares(count) ?? DASH });
}

/** One of the holding's tiles, ready for `Kpi` in either layout. */
/**
 * A phone holder's first screen: where the price stands, what the holding is
 * worth, what it has made and today's move, and a standing exit rule that has
 * been hit — before "the reading", which answers a different question (what
 * the app thinks of the company) than the one a holder opens the page with
 * (how is mine doing, and is there anything I told myself to do).
 *
 * The same three figures `positionTiles` builds for the desktop's price row,
 * drawn as one row; the weight is a line under it. Nothing is drawn for a
 * name not held.
 */
export function HoldingStrip({
  position,
  quote,
  units,
  mine,
  ticker,
}: {
  position: TickerPosition | null;
  quote: Quote | null;
  units: boolean;
  mine: Mine | null;
  ticker: string;
}) {
  const t = useT();
  if (!position?.held || !isNum(quote?.price)) return null;
  const dayPct = quote.pct ?? null;
  const dim = quote.market_open === false;
  const [value, gain, weight] = positionTiles(
    position,
    quote.price,
    dayPct,
    dim,
    quote,
    units,
    t,
  );
  if (!value || !gain || !weight) return null;
  const extended = quote.session === "pre" || quote.session === "post";
  const hit = mine
    ? marks(mine.rules, mine.entries, quote.price, true, ticker).find(
        (one) => one.kind === "exit" && one.key === "ticker.mine_exit_hit",
      )
    : undefined;
  const cell = (tile: Tile, chip: ChipSpec | null | undefined) => (
    <div className="tk-hold-cell">
      <span className="tk-hold-label">
        <KpiLabel label={tile.label} help={tile.help} />
      </span>
      <b className="tk-hold-fig">{tile.value}</b>
      <Chip chip={chip} />
    </div>
  );
  return (
    <div className="tk-hold">
      <div className="tk-hold-price">
        <span className="tk-hold-level">
          {price(quote.price, { digits: 2 }) ?? DASH}
        </span>
        {quote.currency ? (
          <span className="tk-hero-session">{quote.currency}</span>
        ) : null}
        <Chip
          chip={chipFor(
            dayPct,
            dayPct === null
              ? null
              : `${decimal(dayPct * 100, { digits: 2, signed: "always" }) ?? DASH}%`,
            dim,
          )}
        />
        {extended && quote.session ? (
          <span className="tk-hero-session">
            {t(`ticker.session_${quote.session}`)}
          </span>
        ) : null}
      </div>
      <div className="tk-hold-card" role="group" aria-label={t("ticker.your_position")}>
        {cell(value, value.chip)}
        {cell(gain, gain.chip)}
        <div className="tk-hold-cell">
          <span className="tk-hold-label">{weight.label}</span>
          <b className="tk-hold-fig">{weight.value}</b>
          {weight.note ? <span className="tk-hold-note">{weight.note}</span> : null}
        </div>
      </div>
      {hit && mine ? (
        <button type="button" className="tk-hold-alert" onClick={mine.openJournal}>
          <Glyph name="warning" size={18} />
          <span className="tk-hold-alert-text">
            <b>{t("ticker.mine_exit_hit")}</b>
            <span>{t("ticker.mine_exit_hit_sub")}</span>
          </span>
          <Glyph name="chevron_right" size={18} />
        </button>
      ) : null}
    </div>
  );
}

type Tile = {
  key: "value" | "gain" | "weight";
  label: string;
  help?: string;
  value: string;
  chip?: ChipSpec | null;
  note?: string;
  noteTone?: Tone | null;
};

/**
 * The holding's three figures: value, gain and weight, in this order and in
 * the reader's own money.
 *
 * One function for both layouts — the phone tiles and the desktop price row —
 * because the arithmetic is the part that must not differ. The native value
 * is the count times the price on the tile; it is restated through the same
 * rate `/quote` restated the price with (which also absorbs a minor-unit
 * listing — pence against pounds), and falls back to `/position`'s own pass,
 * a close older than the tile, marked "≈". The gain is that value less the
 * basis `/position` carries in the reader's money at each trade's rate, so
 * it is the gain the Portfolio page prints, FX moves included; without that
 * basis it is the native gain, which says less and is labelled as such by
 * its currency.
 */
function positionTiles(
  position: TickerPosition,
  live: number | null,
  dayPct: number | null,
  dim: boolean,
  quote: Quote | null,
  units: boolean,
  t: Translate,
): Tile[] {
  const count = position.shares ?? null;
  const native = position.currency ?? "";
  const base = position.base ?? null;
  const valueNative = count !== null && live !== null ? count * live : null;
  // Case-sensitive on purpose: "GBp" is not "GBP", and a pence value printed
  // as pounds is a hundredfold.
  const sameMoney = Boolean(native && base && native === base);
  const rate =
    quote && isNum(quote.price_base) && isNum(quote.price) && quote.price !== 0
      ? quote.price_base / quote.price
      : null;
  let valueBase: number | null = null;
  let approxValue = false;
  if (valueNative !== null && sameMoney) {
    valueBase = valueNative;
  } else if (valueNative !== null && rate !== null) {
    valueBase = valueNative * rate;
  } else if (isNum(position.value)) {
    valueBase = position.value;
    approxValue = true;
  }
  const money_ = (value: number) => inMoney(value, base);

  // Today's move in the reader's money: the value now against the value
  // before the day's change, off the same percentage the price tile shows.
  const todayBase =
    valueBase !== null && dayPct !== null && dayPct > -1
      ? valueBase - valueBase / (1 + dayPct)
      : null;
  const value: Tile = {
    key: "value",
    label: t("ticker.position_value"),
    help: t("ticker.position_value_help"),
    value:
      valueBase === null
        ? valueNative === null
          ? DASH
          : inMoney(valueNative, native)
        : `${approxValue ? "≈ " : ""}${money_(valueBase)}`,
    chip:
      todayBase === null
        ? null
        : chipFor(
            dayPct,
            t("ticker.today_chip", { amt: signedMoney(todayBase, base) }),
            dim,
          ),
    note:
      valueBase !== null && valueNative !== null && !sameMoney
        ? inMoney(valueNative, native)
        : "",
  };

  const basis = position.cost_base ?? null;
  let gainBase: number | null = null;
  let gainNative: number | null = null;
  if (valueBase !== null && isNum(basis)) {
    gainBase = valueBase - basis;
  } else if (valueNative !== null && isNum(position.cost_native)) {
    gainNative = valueNative - position.cost_native;
  }
  const gainPct =
    gainBase !== null && isNum(basis) && basis !== 0
      ? gainBase / basis
      : gainNative !== null && isNum(position.cost_native) && position.cost_native !== 0
        ? gainNative / position.cost_native
        : null;
  const gain: Tile = {
    key: "gain",
    label: t("ticker.unrealised_pl"),
    help: t("ticker.unrealised_pl_help"),
    value:
      gainBase !== null
        ? signedMoney(gainBase, base)
        : gainNative !== null
          ? signedMoney(gainNative, native)
          : DASH,
    chip: chipFor(
      gainPct,
      gainPct === null
        ? null
        : (percent(gainPct, { digits: 2, signed: "always", tight: true }) ?? DASH),
    ),
    note: isNum(position.avg_cost_native)
      ? t("ticker.avg_cost_note", {
          avg:
            price(position.avg_cost_native, {
              currency: native || undefined,
              digits: 2,
            }) ?? DASH,
        })
      : "",
  };

  const weight: Tile = {
    key: "weight",
    label: t("ticker.pct_portfolio"),
    help: t("ticker.pct_portfolio_help"),
    value: isNum(position.weight) ? `${num(position.weight * 100, 1)}%` : DASH,
    note: count === null ? "" : countNote(t, count, units),
  };

  return [value, gain, weight];
}
