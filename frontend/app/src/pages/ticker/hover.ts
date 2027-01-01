/**
 * What the price chart's hover box says.
 *
 * One box per bar, titled with the bar's own stamp, and one row per trace that
 * has a point there — the price (with OHLC under it on candles), each moving
 * average, the reader's fills, and the dividend and results diamonds. Each
 * row wears its trace's swatch, labels are muted and values bold, and the only
 * colour inside a row is the change it reports. This module builds those rows;
 * the chart only draws them.
 *
 * The strings are the catalog's own, which are written for Plotly and carry
 * `<b>`, `<br>` and a `<span style='color:{color}'>` around the one figure a
 * row colours. `markup` reads that small dialect into parts instead of
 * stripping it, so the emphasis lands where the catalog puts it rather than
 * on the whole line — and no catalog string is ever handed to the DOM as HTML.
 *
 * Pure, and tested, because a return measured against the wrong close or a
 * fill on the wrong bar renders perfectly and means something else.
 */

import type { EventLine } from "./events";
import { sellLine } from "./events";
import { type Translate } from "./format";
import type { Trade } from "./types";
import { calendarDay } from "../../shell/dates";
import { DASH, compact, decimal, price as money, shares } from "../../shell/format";

/** A run of text inside a row, and how it is set. */
export type TipPart = { text: string; bold?: boolean; tone?: "up" | "down" | "dim" };

/**
 * One row of the box. `text` is the plain reading (the key, and what a test
 * reads); `parts` is how it is drawn; `swatch` the colour of the trace it
 * belongs to, as Plotly's unified box prefixes every row with one.
 */
export type HoverRow = {
  text: string;
  parts: TipPart[];
  swatch?: string;
};

/** Where the "{color}" slot of a catalog string is filled, and read back. */
const UP = "__up__";
const DOWN = "__down__";

/**
 * The catalog's hover dialect as rows of parts: `<br>` starts a row, `<b>`
 * bolds, a `<span style='color:…'>` colours by the sentinel `colorSlot()` wrote
 * into it. Any other tag is dropped and its text kept.
 */
export function markup(html: string): TipPart[][] {
  const rows: TipPart[][] = [];
  for (const chunk of html.split(/<br\s*\/?>/i)) {
    const parts: TipPart[] = [];
    let bold = 0;
    const tones: (TipPart["tone"] | undefined)[] = [];
    for (const token of chunk.split(/(<[^>]*>)/)) {
      if (!token) continue;
      if (token.startsWith("<")) {
        const tag = token.toLowerCase();
        if (tag === "<b>") bold++;
        else if (tag === "</b>") bold = Math.max(0, bold - 1);
        else if (tag.startsWith("<span")) {
          tones.push(tag.includes(UP) ? "up" : tag.includes(DOWN) ? "down" : undefined);
        } else if (tag === "</span>") tones.pop();
        continue;
      }
      const tone = [...tones].reverse().find(Boolean);
      const part: TipPart = { text: token };
      if (bold) part.bold = true;
      if (tone) part.tone = tone;
      parts.push(part);
    }
    // Plotly collapses the double spaces the catalog uses as a gap; a row
    // that is only whitespace (a leading `<br>`) is no row at all.
    if (parts.some((part) => part.text.trim())) rows.push(parts);
  }
  return rows;
}

/** A value for the `{color}` slot, so `markup` can tell the tone back. */
function colorSlot(value: number | null): string {
  return value === null ? "" : value >= 0 ? UP : DOWN;
}

function toneOf(value: number): "up" | "down" {
  return value >= 0 ? "up" : "down";
}

function row(parts: TipPart[], swatch?: string): HoverRow {
  return {
    text: parts
      .map((part) => part.text)
      .join("")
      .replace(/\s+/g, " ")
      .trim(),
    parts,
    swatch,
  };
}

/**
 * One trace's entry, which may run over several rows: Plotly draws the swatch
 * once, beside the first, and the `<br>` continuations sit under it.
 */
function rows(html: string, swatch?: string): HoverRow[] {
  return markup(html).map((parts, at) => row(parts, at === 0 ? swatch : undefined));
}

/**
 * The box's title: the bar's own day ("12 Oct 2026"), with the clock on an
 * intraday range. Not the axis label: on a multi-year window that collapses
 * to a month, over a bar that is one day.
 */
export function hoverTitle(stamp: string, intraday: boolean): string {
  const clean = stamp.replace("T", " ");
  const day = calendarDay(clean.slice(0, 10));
  return intraday ? `${day} ${clean.slice(11, 16)}` : day;
}

/**
 * A fill on the chart: the bar it is drawn on, and the fill.
 *
 * Every buy and every sell dated on or after the window's first bar is drawn,
 * and nothing older — a 2022 entry on a one-year chart is off the left edge,
 * not piled onto its first candle. A fill on a closed day lands on the next
 * bar.
 */
export type Fill = { index: number; trade: Trade };

/** The legend layer a fill belongs to. */
export function fillLayer(trade: Trade): "buys" | "rewards" | "sells" {
  if (trade.action !== "buy") return "sells";
  return trade.reward ? "rewards" : "buys";
}

export function placeFills(trades: Trade[], days: string[]): Fill[] {
  const first = days[0];
  if (first === undefined) return [];
  const out: Fill[] = [];
  for (const trade of trades) {
    if (trade.action !== "buy" && trade.action !== "sell") continue;
    const day = trade.date.slice(0, 10);
    if (day < first.slice(0, 10)) continue;
    const index = days.findIndex((stamp) => stamp.slice(0, 10) >= day);
    out.push({ index: index === -1 ? days.length - 1 : index, trade });
  }
  return out;
}

/**
 * The price row, and the open/high/low under it on candles: "Price  187.40
 * +1.23%", the change being the bar's move on the previous close.
 */
export function priceRows(
  args: {
    close: number | null;
    prev: number | null;
    ohlc: { open: number | null; high: number | null; low: number | null } | null;
    swatch: string;
  },
  t: Translate,
): HoverRow[] {
  const { close, prev, ohlc, swatch } = args;
  const move = close !== null && prev ? (close / prev - 1) * 100 : null;
  const parts: TipPart[] = [
    { text: t("ticker.price"), tone: "dim" },
    { text: "  " },
    { text: close === null ? DASH : (money(close, { digits: 2 }) ?? DASH), bold: true },
  ];
  if (move !== null) {
    parts.push(
      { text: "  " },
      {
        text: `${decimal(move, { digits: 2, signed: "always" }) ?? DASH}%`,
        bold: true,
        tone: toneOf(move),
      },
    );
  }
  const out = [row(parts, swatch)];
  if (ohlc) {
    const detail = t("ticker.hover_ohlc", {
      open: money(ohlc.open, { digits: 2 }) ?? DASH,
      high: money(ohlc.high, { digits: 2 }) ?? DASH,
      low: money(ohlc.low, { digits: 2 }) ?? DASH,
    });
    out.push(row([{ text: detail, tone: "dim" }]));
  }
  return out;
}

/** Sessions a bar's volume is weighed against. */
const VOLUME_SESSIONS = 20;

/**
 * The mean volume of the sessions before `index`, or null with fewer than a
 * quarter of them traded. Zero is a feed with no volume (an index), not a
 * quiet day, so it is left out rather than dragging the mean down.
 */
export function volumeAverage(
  volumes: (number | null)[],
  index: number,
): number | null {
  const traded = volumes
    .slice(Math.max(0, index - VOLUME_SESSIONS), index)
    .filter((value): value is number => typeof value === "number" && value > 0);
  if (traded.length < VOLUME_SESSIONS / 4) return null;
  return traded.reduce((sum, value) => sum + value, 0) / traded.length;
}

/**
 * "volume 339.7M · 5.2× 20-session avg", muted: the ratio is what says a day
 * was news, the bare count means little. Nothing when the feed has no volume.
 */
export function volumeRow(
  volume: number | null,
  average: number | null,
  t: Translate,
): HoverRow | null {
  if (volume === null || volume === undefined || volume <= 0) return null;
  const count = compact(volume, { digits: 1 }) ?? DASH;
  const text = average
    ? t("ticker.hover_volume_avg", {
        volume: count,
        ratio: decimal(volume / average, { digits: 1 }),
        sessions: VOLUME_SESSIONS,
      })
    : t("ticker.hover_volume", { volume: count });
  return row([{ text, tone: "dim" }]);
}

/** The RSI's zone: under 30 oversold, over 70 overbought, the rest neutral. */
export type RsiBand = "oversold" | "neutral" | "overbought";

export function rsiBand(value: number): RsiBand {
  return value < 30 ? "oversold" : value > 70 ? "overbought" : "neutral";
}

/**
 * "RSI (14)  54.3", muted name and bold value, like an average's row — the
 * value is an index from 0 to 100, never money. Nothing while it warms up.
 */
export function rsiRow(value: number | null | undefined, swatch: string, t: Translate) {
  if (value === null || value === undefined) return null;
  return row(
    [
      { text: t("ticker.rsi_label"), tone: "dim" },
      { text: "  " },
      { text: decimal(value, { digits: 1 }), bold: true },
    ],
    swatch,
  );
}

/** "SMA50  201.33" — muted name, bold value; nothing where it is still warming up. */
export function averageRow(name: string, value: number | null, swatch: string) {
  if (value === null || value === undefined) return null;
  return row(
    [
      { text: name, tone: "dim" },
      { text: "  " },
      { text: money(value, { digits: 2 }) ?? DASH, bold: true },
    ],
    swatch,
  );
}

/**
 * A fill's rows. A buy: size @ price · date, then its return to the LAST CLOSE
 * OF THE RANGE (not the end of a zoom), then the blended average so the lot
 * can be read against the whole position. A sell: size @ price · date and
 * nothing else — no return is priced on a sale.
 */
export function fillRows(
  fill: Trade,
  args: { last: number | null; avgCost: number | null; swatch: string },
  t: Translate,
): HoverRow[] {
  const { last, avgCost, swatch } = args;
  const qty = shares(fill.quantity, { fixed: true }) ?? DASH;
  if (fill.reward) {
    return rows(
      t("ticker.hover_reward", {
        qty,
        price: money(fill.price, { digits: 2 }) ?? DASH,
        date: calendarDay(fill.date),
      }),
      swatch,
    );
  }
  if (fill.action === "sell") {
    return rows(
      sellLine(
        qty,
        money(fill.price, { digits: 2 }) ?? DASH,
        calendarDay(fill.date),
        t,
      ),
      swatch,
    );
  }
  const pct = last !== null && fill.price ? (last / fill.price - 1) * 100 : 0;
  let html = t("ticker.hover_buy", {
    qty,
    price: money(fill.price, { digits: 2 }) ?? DASH,
    date: calendarDay(fill.date),
    color: colorSlot(pct),
    pct: decimal(pct, { digits: 2, signed: "always" }) ?? DASH,
    last: money(last, { digits: 2 }) ?? DASH,
  });
  if (avgCost)
    html += t("ticker.hover_avg_buy", { avg: money(avgCost, { digits: 2 }) ?? DASH });
  return rows(html, swatch);
}

/**
 * A dividend or results diamond's rows. The event line's `emphasis` is the one
 * figure coloured inside it (the surprise), in the line's tone; the
 * rest of the row stays neutral.
 */
export function eventRows(lines: EventLine[], swatch: string): HoverRow[] {
  const out: HoverRow[] = [];
  for (const line of lines) {
    let html = line.text;
    if (line.emphasis && line.tone) {
      const mark = line.tone === "up" ? UP : DOWN;
      html = html.replace(
        line.emphasis,
        `<span style='color:${mark}'><b>${line.emphasis}</b></span>`,
      );
    }
    // Every event is its own diamond, so each one's first row carries it.
    out.push(...rows(html, swatch));
  }
  return out;
}
