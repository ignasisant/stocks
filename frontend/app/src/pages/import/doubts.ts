/**
 * What a review asks and shows, one thing at a time: the pure half of
 * `Review.tsx`.
 *
 * A review is the server's reading (`batch`) plus what the reader said of it:
 * the rows they left out, the prices they stand by, where the lot came from.
 * The questions are never stored. They are read off the batch each time
 * (`doubtsOf`), so an answer that settles two of them settles both, and one
 * that breaks a row asks about it.
 *
 * Only two answers are given here: a row left out that nothing leaned on, and
 * a price that stands or loses its misread comma. Every other change goes back
 * to the server (`POST /import/recheck`), because a purchase added can make a
 * refused sale good and one taken out can break another.
 */

import type { Ask, Issue, Meaning, Preview, Row } from "./api";
import { soldAll } from "../../ui/dust";
import { inDoubt } from "./fixes";

const PRICE = "validate.price_doubt";
const OVERSOLD = "validate.oversell";
const TICKER = "validate.ticker_doubt";
const NO_COST = "validate.no_cost";

/** Past this many refused rows the file is misread whole, or carries a kind of
 *  row nothing here reads: one screen lists them, not a screen each. */
const MANY = 5;

export type Review = {
  batch: Preview;
  /** Rows the reader left out, newest last: each can be brought back. */
  out: Row[];
  /** Rows whose odd price the reader confirmed, by `rowKey`. */
  sure: string[];
  /** Codes with no known listing were shown, and the reader went on. */
  placed: boolean;
  /** The origin the reader named, where the file does not say. */
  broker: string;
  /** Write the rows the book already holds too. */
  keep: boolean;
  /** What the reader said the statement's words mean, and those they could not. */
  said: Record<string, Meaning>;
  unknown: string[];
};

export type Doubt =
  | { kind: "word"; ask: Ask }
  | { kind: "tickers"; codes: string[] }
  | { kind: "sold"; ticker: string; rows: Row[]; selling: number; held: number }
  | { kind: "cost"; row: Row; others: Row[] }
  | { kind: "price"; row: Row; close: number; fixed: number | null }
  | { kind: "refused"; row: Row }
  | { kind: "refusals"; rows: Row[] }
  | { kind: "unlisted"; codes: string[] }
  | { kind: "broker" };

export const opened = (batch: Preview): Review => ({
  batch,
  out: [],
  sure: [],
  placed: false,
  broker: "",
  keep: false,
  said: {},
  unknown: [],
});

/** A row by what it says: the same row read again is the same row. */
export const rowKey = (row: Row): string =>
  [
    row.date,
    row.ticker,
    row.action,
    row.quantity,
    row.price,
    row.currency,
    row.fee,
    row.note,
  ].join("|");

const find = (row: Row, key: string): Issue | undefined =>
  row.issues.find((issue) => issue.key === key);

/** It arrived, and the statement does not say what it had cost. */
export const costless = (row: Row): boolean => find(row, NO_COST) !== undefined;

const byDate = (a: Row, b: Row) => a.date.localeCompare(b.date);

/** Every row still in the lot, good and refused, oldest first. */
export const rowsOf = (batch: Preview): Row[] =>
  [...batch.importable, ...batch.rejected].sort(byDate);

/** `rows` without the first row that says the same as `row`. */
export function without(rows: Row[], row: Row): Row[] {
  const at = rows.findIndex((other) => rowKey(other) === rowKey(row));
  return at < 0 ? rows : [...rows.slice(0, at), ...rows.slice(at + 1)];
}

const asNumber = (value: unknown): number | null => {
  const n = typeof value === "number" ? value : Number(value);
  return value !== undefined && value !== "" && Number.isFinite(n) ? n : null;
};

/** What is left to ask, in the order it is asked. */
export function doubtsOf(review: Review): Doubt[] {
  const { batch, sure } = review;
  const doubts: Doubt[] = [];
  // First: its answer reads the file again, and every other doubt with it.
  for (const ask of batch.asks ?? [])
    if (!review.unknown.includes(ask.word)) doubts.push({ kind: "word", ask });
  if (batch.doubted?.length) doubts.push({ kind: "tickers", codes: batch.doubted });

  // One question a company, whose missing purchase is one however many sales
  // it leaves short.
  const short = new Map<string, Row[]>();
  const refused: Row[] = [];
  for (const row of [...batch.rejected].sort(byDate)) {
    const only = row.issues.every((i) => i.severity !== "error" || i.key === OVERSOLD);
    if (find(row, OVERSOLD) && only)
      short.set(row.ticker, [...(short.get(row.ticker) ?? []), row]);
    else refused.push(row);
  }
  for (const [ticker, rows] of short) {
    doubts.push({
      kind: "sold",
      ticker,
      rows,
      selling: rows.reduce((sum, row) => sum + row.quantity, 0),
      held: Math.max(0, asNumber(find(rows[0]!, OVERSOLD)?.params.held) ?? 0),
    });
  }
  for (const row of batch.importable) {
    // One the book already holds is not going in, whatever its price.
    if (row.duplicate && !review.keep) continue;
    const issue = find(row, PRICE);
    const close = asNumber(issue?.params.close);
    if (!issue || close === null || sure.includes(rowKey(row))) continue;
    doubts.push({ kind: "price", row, close, fixed: asNumber(issue.params.fixed) });
  }
  // Shares that came in with no cost: at 0 all they are worth is a gain. A
  // parser's are its own business; these are here on the reader's word.
  const free = batch.platform === "llm" ? batch.importable.filter(costless) : [];
  for (const row of free)
    if (!row.duplicate || review.keep) doubts.push({ kind: "cost", row, others: free });
  if (refused.length > MANY) doubts.push({ kind: "refusals", rows: refused });
  else doubts.push(...refused.map((row): Doubt => ({ kind: "refused", row })));
  if (batch.unlisted?.length && !review.placed)
    doubts.push({ kind: "unlisted", codes: batch.unlisted });
  // Last: it is about the lot, not about what is in it.
  if (batch.needs_broker && !review.broker && batch.importable.length > 0)
    doubts.push({ kind: "broker" });
  return doubts;
}

/** The file read again with a word explained: every other doubt starts over. */
export const reread = (
  review: Review,
  batch: Preview,
  said: Record<string, Meaning>,
): Review => ({ ...opened(batch), said, unknown: review.unknown });

/** A row was put right by hand, so the reading that gave it is not one to keep. */
export const misread = (review: Review): Review => ({
  ...review,
  batch: {
    ...review.batch,
    recipe: review.batch.recipe && { ...review.batch.recipe, wrong: true },
  },
});

/** Leave refused rows out: nothing leaned on them, so nothing is asked again. */
export function dropped(review: Review, rows: Row[]): Review {
  return {
    ...review,
    batch: {
      ...review.batch,
      rejected: rows.reduce((left, row) => without(left, row), review.batch.rejected),
    },
    out: [...review.out, ...rows],
  };
}

const settled = (row: Row): Row => ({
  ...row,
  issues: row.issues.filter((issue) => issue.key !== PRICE),
});

/** The price is the one the reader paid. */
export const confirmed = (review: Review, row: Row): Review => ({
  ...review,
  sure: [...review.sure, rowKey(row)],
});

/** The price with its comma put right, which the day's close already backs. */
export function repriced(review: Review, row: Row, price: number): Review {
  const scale = price / row.price;
  const next = settled({
    ...row,
    price,
    cash: row.cash == null ? row.cash : row.cash * scale,
    gain: null,
  });
  const at = review.batch.importable.findIndex((r) => rowKey(r) === rowKey(row));
  if (at < 0) return review;
  const importable = review.batch.importable.map((r, i) => (i === at ? next : r));
  return misread({ ...review, batch: { ...review.batch, importable } });
}

/**
 * The server's second reading of corrected rows, over what only the file could
 * say: who read it, what it left out, and the names still in doubt, which are
 * asked of a file once and never of rows typed back.
 */
export function merged(before: Preview, after: Preview): Preview {
  const codes = new Set(after.importable.map((row) => row.ticker));
  const doubted = (before.doubted ?? []).filter((code) => codes.has(code));
  const issues = new Map(
    before.importable.flatMap((row) => {
      const issue = find(row, TICKER);
      return issue ? [[`${row.ticker}|${row.currency}`, issue] as const] : [];
    }),
  );
  const said = (batch: Preview, code: string) =>
    rowsOf(batch)
      .filter((row) => row.ticker === code)
      .map(rowKey)
      .sort()
      .join("\n");
  const same = (code: string) => said(before, code) === said(after, code);
  const unsettled = (before.unsettled ?? []).filter(same);
  return {
    ...after,
    platform: before.platform,
    label: before.label,
    unavailable: before.unavailable,
    skipped: before.skipped,
    columns: before.columns,
    asks: before.asks,
    recipe: before.recipe,
    recalled: before.recalled,
    // Only the file knows its totals: what was off stays off for the names
    // the correction did not touch. That it added up is not said again.
    settled: unsettled.length > 0 ? false : null,
    unsettled,
    earlier: (before.earlier ?? []).filter(same),
    doubted,
    importable: after.importable.map((row) => {
      const issue = issues.get(`${row.ticker}|${row.currency}`);
      return issue && doubted.includes(row.ticker) && !inDoubt(row)
        ? { ...row, issues: [...row.issues, issue] }
        : row;
    }),
  };
}

export type Position = {
  ticker: string;
  rows: Row[];
  /** Shares left after the rows; null where they alone cannot say. */
  held: number | null;
  /** What a held share cost on average, in `currency`. */
  average: number | null;
  currency: string;
};

/** What each kind of row does to the shares. A kind missing here (a merger)
 *  leaves the count unsaid rather than wrong. */
const NEUTRAL = new Set(["dividend", "capital", "fee"]);

/**
 * The lot by company, the most rows first: how a reader recognises a book.
 * `known` are the companies already held, whose count these rows do not make.
 */
export function positionsOf(
  rows: Row[],
  known: ReadonlySet<string> = new Set(),
): Position[] {
  const groups = new Map<string, Row[]>();
  for (const row of [...rows].sort(byDate))
    groups.set(row.ticker, [...(groups.get(row.ticker) ?? []), row]);
  return [...groups]
    .map(([ticker, own]): Position => {
      let held = 0;
      let cost = 0;
      let told = !known.has(ticker.toUpperCase());
      for (const row of own) {
        if (row.action === "buy" || row.action === "transfer_in") {
          held += row.quantity;
          cost += row.quantity * row.price;
        } else if (row.action === "sell" || row.action === "transfer_out") {
          if (
            row.action === "sell" &&
            soldAll(row.quantity, held, row.price, row.currency)
          ) {
            // Rounding in the fractions: the sale sold what there was.
            cost = 0;
            held = 0;
            continue;
          }
          cost -= held > 0 ? cost * Math.min(1, row.quantity / held) : 0;
          held -= row.quantity;
        } else if (row.action === "split") held *= row.quantity || 1;
        else if (!NEUTRAL.has(row.action)) told = false;
      }
      const currency = own[0]!.currency;
      const one = own.every((row) => row.currency === currency);
      // A hair under nothing is rounding in the fractions, not a short sale.
      if (Math.abs(held) < 1e-6) held = 0;
      if (held < 0) told = false;
      return {
        ticker,
        rows: own,
        held: told ? held : null,
        average: told && one && held > 0 && cost > 0 ? cost / held : null,
        currency,
      };
    })
    .sort((a, b) => b.rows.length - a.rows.length || a.ticker.localeCompare(b.ticker));
}

const PAIR = /^([A-Z0-9]{2,})-(EUR|USD|GBP|CHF|CAD|AUD|JPY)$/;

/** The coin of a pair ("BTC-EUR" is held in BTC, not in shares), or "". */
export function coinOf(ticker: string): string {
  return PAIR.exec(ticker)?.[1] ?? "";
}

/** The first and last day of `rows`, or null of none. */
export function spanOf(rows: Row[]): { from: string; to: string } | null {
  const days = rows.map((row) => row.date.slice(0, 10)).sort();
  return days.length ? { from: days[0]!, to: days[days.length - 1]! } : null;
}

/** A company of the file whose trades the book has under another ticker. */
export type Former = {
  ticker: string;
  known: string;
  /** Going in again all the same: a later sale of the file needs their shares. */
  needed: boolean;
  rows: Row[];
};

export function formerTickers(rows: Row[]): Former[] {
  const found = new Map<string, Former>();
  for (const row of rows) {
    const told = row.issues.find((issue) => issue.key.startsWith("validate.renamed_"));
    if (!told) continue;
    const company = found.get(row.ticker) ?? {
      ticker: row.ticker,
      known: String(told.params.known ?? ""),
      needed: told.key === "validate.renamed_needed",
      rows: [],
    };
    company.rows.push(row);
    found.set(row.ticker, company);
  }
  return [...found.values()];
}
