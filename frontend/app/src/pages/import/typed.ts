/** Rows typed by the reader: what a form holds, and the row it says. */

import type { Row } from "./api";
import { dayProblem, priceOf } from "./dating";

/** `starter.TAG`: a typed position, until a statement takes its place. */
export const STARTER = "#inicio";

export type Draft = {
  ticker: string;
  action: string;
  date: string;
  quantity: string;
  price: string;
  currency: string;
};

/** The currencies a listing or a statement is likely to be in; the row's own
 *  and the reader's go before them. */
const COMMON = ["EUR", "USD", "GBP", "GBX", "CHF", "SEK", "DKK", "NOK", "CAD", "JPY"];

export const currenciesFor = (...first: (string | undefined)[]): string[] => [
  ...new Set([...first.filter((code): code is string => !!code), ...COMMON]),
];

/** Where a symbol trades says what it is priced in, near enough to offer. */
export function currencyOf(symbol: string, fallback: string): string {
  const pair = /-([A-Z]{3})$/.exec(symbol);
  if (pair) return pair[1]!;
  const venue = /\.([A-Z]+)$/.exec(symbol)?.[1];
  if (!venue) return "USD";
  const known: Record<string, string> = {
    L: "GBP",
    SW: "CHF",
    ST: "SEK",
    CO: "DKK",
    OL: "NOK",
    TO: "CAD",
    T: "JPY",
  };
  if (known[venue]) return known[venue];
  return ["MC", "DE", "F", "PA", "AS", "MI", "BR", "LS", "HE", "VI", "IR"].includes(
    venue,
  )
    ? "EUR"
    : fallback;
}

const text = (value: number, mark: string) =>
  value > 0 ? String(value).replace(".", mark) : "";

/** `mark`: the reader's decimal mark, so 234,40 is not shown back as 234.4. */
export const draftOf = (row: Row, mark = "."): Draft => ({
  ticker: row.ticker,
  action: row.action,
  date: row.date.slice(0, 10),
  quantity: text(row.quantity, mark),
  price: text(row.price, mark),
  currency: row.currency,
});

/** A payment has no shares: the amount is the whole of it. */
export const isPayment = (action: string): boolean =>
  action === "dividend" || action === "capital" || action === "fee";

/** A split or a transfer is not a price paid, and may say none. */
const needsPrice = (action: string): boolean =>
  action === "buy" || action === "sell" || isPayment(action);

/** The first thing missing or wrong, as its catalog key. */
export function draftProblem(draft: Draft, now?: string): string | null {
  if (!draft.ticker) return "import.rv_need_company";
  if (!draft.date) return "import.rv_need_date";
  const day = dayProblem(draft.date, now);
  if (day) return day;
  if (!isPayment(draft.action) && priceOf(draft.quantity) === null)
    return "import.rv_need_shares";
  if (needsPrice(draft.action) && priceOf(draft.price) === null)
    return "import.rv_need_price";
  return null;
}

/** The row a complete draft says, over the row it corrects when there is one. */
export const rowOf = (draft: Draft, from: Row | null, note = ""): Row => ({
  date: draft.date,
  ticker: draft.ticker,
  action: draft.action,
  quantity: isPayment(draft.action) ? 0 : (priceOf(draft.quantity) ?? 0),
  price: priceOf(draft.price) ?? 0,
  currency: draft.currency,
  fee: from?.fee ?? 0,
  note: from?.note ?? note,
  issues: [],
  duplicate: false,
});
