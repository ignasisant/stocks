/**
 * Every ledger row of this one holding: what went in, what came out, when,
 * at what price and through which broker.
 *
 * The page showed the position and the latest buy, and drew the fills on the
 * chart, but the rows themselves were on no screen: Home lists the last five
 * of the whole book, and a reader checking one fund's contributions against a
 * statement had to ask the chat for them.
 *
 * The rows are the ledger's as imported (`GET /portfolio/transactions`), not
 * the chart's fills: a fill is split-scaled and restated into the listing's
 * currency so it sits on the candles, while a reader reconciling wants the
 * quantity and price the statement printed. `exact` keeps a sibling listing
 * (`ASML` beside `ASML.AS`) out — the same rows the chart marks.
 *
 * Each row's amount is in the reporting currency at its trade date's rate,
 * converted server-side; a row with no rate prints in its own currency rather
 * than at today's.
 *
 * A merger row stores only the ratio. The server adds what crossed (`moved`
 * shares, `basis` cost): on the target's page the arrival reads as the buy it
 * replaces, at the cost carried, and on the source's as the exit. Neither is
 * money in or out, so the cost they carried heads the card on lines of its
 * own rather than as a contribution or a withdrawal.
 */

import { useState } from "react";
import type { Transaction, Transactions } from "../../api.gen";
import { calendarDay } from "../../shell/dates";
import { DASH, money, percent, price as asPrice, shares } from "../../shell/format";
import { useLang, useT } from "../../shell/i18n";
import { Loaded, Skeleton } from "../../shell/Layout";
import { useApi } from "../../shell/useApi";
import { soldAll } from "../../ui/dust";
import { getTransactions } from "./data";
import type { Translate } from "./format";
import type { TickerPosition } from "./types";
import { Card, Empty, Metric, Metrics, Note, Scroll, Segmented, useMobile } from "./ui";

/** Rows on show before the rest fold behind their count. */
export const FOLD_ROWS = 8;

/** What the type filter offers: each kind groups the ledger verbs that read alike. */
const KINDS = {
  buy: ["buy", "merger_in", "transfer_in"],
  sell: ["sell", "merger_out", "transfer_out"],
  income: ["dividend", "capital"],
} as const;
type Kind = "all" | keyof typeof KINDS;

/** Whether the filter lists a row. A reward is income, never a buy. */
function ofKind(tx: Transaction, kind: keyof typeof KINDS): boolean {
  if (tx.reward) return kind === "income";
  return (KINDS[kind] as readonly string[]).includes(tx.action);
}

/**
 * The factor that turns each row's price into today's shares: the product of
 * the splits dated after it. Keyed by the row's place in `rows`.
 */
export function splitFactors(rows: Transaction[]): Map<number, number> {
  const order = rows
    .map((tx, at) => ({ tx, at }))
    .sort((a, b) => a.tx.date.localeCompare(b.tx.date) || b.at - a.at);
  const out = new Map<number, number>();
  let factor = 1;
  for (const { tx, at } of [...order].reverse()) {
    out.set(at, factor);
    if (tx.action === "split" && tx.quantity > 0) factor *= tx.quantity;
  }
  return out;
}

/** Ledger verbs the import catalog has a word for; anything else prints raw. */
const VERBS = new Set([
  "buy",
  "sell",
  "dividend",
  "fee",
  "split",
  "capital",
  "transfer_in",
  "transfer_out",
  "merger_out",
  "merger_in",
]);

/** Note prefixes that are buckets rather than brands, so they are translated. */
const GENERIC = new Set(["manual", "unknown", "other"]);

/** The cash a row moved, in its own currency; null where none moved. */
export function nativeAmount(tx: Transaction): number | null {
  switch (tx.action) {
    case "buy":
      return tx.quantity * tx.price + tx.fee;
    case "sell":
      return tx.quantity * tx.price - tx.fee;
    case "dividend":
    case "capital":
      return tx.price;
    case "fee":
      return tx.fee;
    default:
      return null;
  }
}

/** The shares and cost a merger row carried across; null for any other row. */
function carried(
  tx: Transaction,
): { moved: number; basis: number; basisAmount: number | null } | null {
  if (tx.action !== "merger_in" && tx.action !== "merger_out") return null;
  if (!tx.moved || tx.moved <= 0 || tx.basis === null || !Number.isFinite(tx.basis))
    return null;
  return { moved: tx.moved, basis: tx.basis, basisAmount: tx.basis_amount };
}

/** The totals the card heads with, in the reporting currency. */
export type Totals = {
  /** Bought, fees included. */
  invested: number;
  /** Sold, fees taken off. */
  withdrawn: number;
  /** Cost a merger brought in from the source, no cash. */
  mergedIn: number;
  /** Cost a merger carried out to the target, no cash. */
  mergedOut: number;
  /** Dividends and returns of capital. */
  income: number;
  /** Staking and learn rewards: income, and never money put in. */
  rewards: number;
  /** Rows the sums above had to leave out: no rate for their day. */
  unconverted: number;
};

export function totals(rows: Transaction[]): Totals {
  const out: Totals = {
    invested: 0,
    withdrawn: 0,
    mergedIn: 0,
    mergedOut: 0,
    income: 0,
    rewards: 0,
    unconverted: 0,
  };
  for (const tx of rows) {
    const moved = carried(tx);
    if (moved) {
      const into = tx.action === "merger_in" ? "mergedIn" : "mergedOut";
      if (moved.basisAmount === null || !Number.isFinite(moved.basisAmount))
        out.unconverted += 1;
      else out[into] += moved.basisAmount;
      continue;
    }
    // The coin row of a reward repeats its income row, which is counted.
    if (tx.reward && tx.action === "buy") continue;
    const into = tx.reward
      ? "rewards"
      : tx.action === "buy"
        ? "invested"
        : tx.action === "sell"
          ? "withdrawn"
          : tx.action === "dividend" || tx.action === "capital"
            ? "income"
            : null;
    if (!into) continue;
    if (tx.amount === null || !Number.isFinite(tx.amount)) out.unconverted += 1;
    else out[into] += tx.amount;
  }
  return out;
}

/** The broker a row came through: the note's first word, as `stocks.edits` reads it.
 *  A `#tag` the person added (a `#traspaso:` mark) is never the broker. */
export function brokerKey(note: string): string {
  return (note.split(/\s+/).find((w) => w && !w.startsWith("#")) ?? "").toLowerCase();
}

/** The listing's last price, in the major unit a ledger row is priced in. */
export type LastPrice = { price: number | null; currency: string | null };

/**
 * What each buy and sale did, as a fraction: a buy against the last price
 * (what it has made since), a sale against the average cost it closed (what it
 * realized). Keyed by the row's place in `rows`; a row with no answer has no
 * entry.
 *
 * Average cost, as the position card reads it, not the lots a tax method
 * matches: the page has one cost for the holding and this is it. A later split
 * scales an earlier price down to today's shares. A row in another currency
 * than the one compared against gets nothing rather than a gap that is the
 * exchange rate's, and once one has entered the average, so does every sale
 * after it. Shares a merger brought in enter like a buy at the cost they
 * carried; shares a merger took away leave like a sale that realized nothing.
 */
export function rowReturns(
  rows: Transaction[],
  last: LastPrice | null,
): Map<number, number> {
  const out = new Map<number, number>();
  const order = rows
    .map((tx, at) => ({ tx, at }))
    .sort((a, b) => a.tx.date.localeCompare(b.tx.date) || b.at - a.at);
  // Splits after each row: the factor that turns its price into today's.
  const after = new Map<number, number>();
  let factor = 1;
  for (const { tx, at } of [...order].reverse()) {
    after.set(at, factor);
    if (tx.action === "split" && tx.quantity > 0) factor *= tx.quantity;
  }
  let units = 0;
  let cost = 0;
  let currency: string | null = null;
  let mixed = false;
  for (const { tx, at } of order) {
    const ccy = tx.currency.toUpperCase();
    const moved = carried(tx);
    if (moved && tx.action === "merger_in") {
      const paid = moved.basis / moved.moved / (after.get(at) ?? 1);
      if (last?.price && last.currency?.toUpperCase() === ccy && paid > 0)
        out.set(at, last.price / paid - 1);
      if (currency !== null && currency !== ccy) mixed = true;
      currency ??= ccy;
      units += moved.moved;
      cost += moved.basis;
    } else if (tx.action === "merger_out") {
      units = 0;
      cost = 0;
      currency = null;
      mixed = false;
    } else if (tx.action === "buy" && tx.quantity > 0) {
      const paid = tx.price / (after.get(at) ?? 1);
      if (last?.price && last.currency?.toUpperCase() === ccy && paid > 0)
        out.set(at, last.price / paid - 1);
      if (currency !== null && currency !== ccy) mixed = true;
      currency ??= ccy;
      units += tx.quantity;
      cost += tx.quantity * tx.price + tx.fee;
    } else if (tx.action === "split" && tx.quantity > 0) {
      units *= tx.quantity;
    } else if (tx.action === "capital") {
      cost = Math.max(0, cost - tx.price);
    } else if (tx.action === "sell" && tx.quantity > 0 && units > 0) {
      const avg = cost / units;
      if (!mixed && currency === ccy && avg > 0 && tx.price > 0)
        out.set(at, tx.price / avg - 1);
      const sold = Math.min(tx.quantity, units);
      const everything = soldAll(tx.quantity, units, tx.price, ccy);
      cost -= avg * sold;
      units -= sold;
      if (units <= 1e-9 || everything) {
        units = 0;
        cost = 0;
        currency = null;
        mixed = false;
      }
    }
  }
  return out;
}

/**
 * The average price paid: the position's own when it is held (what the
 * position card shows), else every buy's, split-adjusted, when they share a
 * currency — shares a merger brought in counting as bought at their carried
 * cost.
 */
export function averagePrice(
  rows: Transaction[],
  position: TickerPosition,
): { price: number; currency: string } | null {
  if (position.avg_cost_native && position.currency)
    return { price: position.avg_cost_native, currency: position.currency };
  let units = 0;
  let paid = 0;
  let currency: string | null = null;
  const sorted = [...rows].sort((a, b) => a.date.localeCompare(b.date));
  for (const tx of sorted) {
    if (tx.action === "split" && tx.quantity > 0) units *= tx.quantity;
    const moved = tx.action === "merger_in" ? carried(tx) : null;
    if (!moved && (tx.action !== "buy" || tx.quantity <= 0)) continue;
    const ccy = tx.currency.toUpperCase();
    if (currency !== null && currency !== ccy) return null;
    currency = ccy;
    units += moved ? moved.moved : tx.quantity;
    paid += moved ? moved.basis : tx.quantity * tx.price + tx.fee;
  }
  return currency && units > 0 ? { price: paid / units, currency } : null;
}

export function TransactionsSection({
  ticker,
  base,
  position,
  units,
  last,
}: {
  ticker: string;
  base: string;
  /** The holding, for its brokers' names; a new one refetches the rows. */
  position: TickerPosition;
  /** Count in units — a coin — rather than shares. */
  units: boolean;
  /** The listing's last price, what each buy is measured against. */
  last: LastPrice | null;
}) {
  const t = useT();
  // Keyed on the position as well: an edit, an added trade or a repaired
  // split reloads it, and the rows under it must follow.
  const query = useApi(() => getTransactions(ticker, base), [ticker, base, position]);
  return (
    <Card title={t("ticker.tx_title")}>
      <Loaded query={query} skeleton={<Skeleton rows={4} />}>
        {(data) => (
          <Rows data={data} position={position} units={units} last={last} t={t} />
        )}
      </Loaded>
    </Card>
  );
}

function Rows({
  data,
  position,
  units,
  last,
  t,
}: {
  data: Transactions;
  position: TickerPosition;
  units: boolean;
  last: LastPrice | null;
  t: Translate;
}) {
  const lang = useLang();
  const mobile = useMobile();
  const rows = data.transactions;
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<Kind>("all");
  if (rows.length === 0) return <Empty>{t("ticker.tx_empty")}</Empty>;

  const base = data.base ?? undefined;
  const sum = totals(rows);
  const returns = rowReturns(rows, last);
  const average = averagePrice(rows, position);
  const factors = splitFactors(rows);
  // The kinds this holding has rows of; the filter only earns its place once
  // the table folds.
  const kinds = (Object.keys(KINDS) as (keyof typeof KINDS)[]).filter((one) =>
    rows.some((tx) => ofKind(tx, one)),
  );
  const filtered = rows.length > FOLD_ROWS && kinds.length > 1;
  const active: Kind = filtered ? kind : "all";
  const wanted = rows
    .map((tx, at) => ({ tx, at }))
    .filter(({ tx }) => active === "all" || ofKind(tx, active));
  const shown = open ? wanted : wanted.slice(0, FOLD_ROWS);
  const verb = (action: string) => {
    const word = VERBS.has(action) ? t(`import.action_${action}`) : action;
    return word.charAt(0).toUpperCase() + word.slice(1);
  };
  const kindOf = (tx: Transaction) =>
    tx.reward
      ? t(tx.action === "buy" ? "ticker.tx_reward" : "ticker.tx_reward_income")
      : verb(tx.action);
  const brands = new Map(position.custody.map((one) => [one.broker, one.name]));
  const broker = (tx: Transaction) => {
    const key = brokerKey(tx.note);
    if (!key || GENERIC.has(key)) return t(`portfolio.broker_${key || "unknown"}`);
    return (
      brands.get(key) || key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
    );
  };
  const quantity = (tx: Transaction) => {
    // A merger's stored quantity is the ratio; the shares it moved say more.
    const moved = carried(tx);
    if (moved)
      return `${shares(moved.moved) ?? DASH} (×${shares(tx.quantity, { open: true })})`;
    // A split's quantity is the ratio (target shares apiece).
    if (
      tx.action === "split" ||
      tx.action === "merger_out" ||
      tx.action === "merger_in"
    )
      return tx.quantity ? `×${shares(tx.quantity, { open: true })}` : DASH;
    if (tx.action === "dividend" || tx.action === "capital" || tx.action === "fee")
      return DASH;
    return shares(tx.quantity) ?? DASH;
  };
  // A dividend's or a return of capital's price column holds its total, which
  // the amount already says: a per-share price there would be a misreading.
  // A merger row's price is the cost each share carried, not a trade's.
  const price = (tx: Transaction) => {
    const moved = carried(tx);
    if (moved)
      return (
        asPrice(moved.basis / moved.moved, { currency: tx.currency, digits: 2 }) ?? DASH
      );
    return tx.action === "buy" || tx.action === "sell"
      ? (asPrice(tx.price, { currency: tx.currency, digits: 2 }) ?? DASH)
      : DASH;
  };
  // A buy that a later split restated: what its price is per share today.
  const today = (tx: Transaction, index: number) => {
    const factor = factors.get(index) ?? 1;
    return tx.action === "buy" && factor !== 1 && tx.price > 0
      ? (asPrice(tx.price / factor, { currency: tx.currency, digits: 2 }) ?? null)
      : null;
  };
  const fee = (tx: Transaction) =>
    tx.fee ? (money(tx.fee, { currency: tx.currency, digits: 2 }) ?? DASH) : DASH;
  const amount = (tx: Transaction) => {
    const moved = carried(tx);
    if (moved)
      return (
        (base && moved.basisAmount !== null
          ? money(moved.basisAmount, { currency: base, digits: 2 })
          : money(moved.basis, { currency: tx.currency, digits: 2 })) ?? DASH
      );
    return (
      (base && tx.amount !== null
        ? money(tx.amount, { currency: base, digits: 2 })
        : money(nativeAmount(tx), { currency: tx.currency, digits: 2 })) ?? DASH
    );
  };
  const tone = (tx: Transaction) =>
    tx.action === "sell" || tx.action === "merger_out"
      ? "tk-tx-out"
      : tx.action === "buy" || tx.action === "merger_in"
        ? "tk-tx-in"
        : undefined;
  const key = (tx: Transaction, index: number) =>
    String(tx.id ?? `${tx.date}-${tx.action}-${index}`);
  const inBase = (value: number) => money(value, { currency: base, digits: 2 }) ?? DASH;
  const count = t(units ? "ticker.tx_col_units" : "ticker.tx_col_shares");
  const change = (index: number) => {
    const value = returns.get(index);
    return value === undefined ? DASH : (percent(value, { signed: true }) ?? DASH);
  };
  const changeTone = (index: number) => {
    const value = returns.get(index);
    if (value === undefined || value === 0) return "tk-tx-num";
    return value > 0 ? "tk-tx-num tk-is-green" : "tk-tx-num tk-is-red";
  };

  return (
    <>
      <Metrics>
        <Metric
          label={t("ticker.tx_invested")}
          value={inBase(sum.invested)}
          note={
            data.total === 1
              ? t("ticker.tx_count_one")
              : t("ticker.tx_count_n", { n: data.total })
          }
        />
        {average ? (
          <Metric
            label={t("ticker.tx_average")}
            value={
              asPrice(average.price, { currency: average.currency, digits: 2 }) ?? DASH
            }
          />
        ) : null}
        {sum.withdrawn ? (
          <Metric label={t("ticker.tx_withdrawn")} value={inBase(sum.withdrawn)} />
        ) : null}
        {sum.mergedIn ? (
          <Metric
            label={t("ticker.tx_merged_in")}
            value={inBase(sum.mergedIn)}
            note={t("ticker.tx_merged_note")}
          />
        ) : null}
        {sum.mergedOut ? (
          <Metric
            label={t("ticker.tx_merged_out")}
            value={inBase(sum.mergedOut)}
            note={t("ticker.tx_merged_note")}
          />
        ) : null}
        {sum.rewards ? (
          <Metric label={t("ticker.tx_rewards")} value={inBase(sum.rewards)} />
        ) : null}
        {sum.income ? (
          <Metric label={t("ticker.tx_income")} value={inBase(sum.income)} />
        ) : null}
      </Metrics>
      {filtered ? (
        <Segmented<Kind>
          label={t("ticker.tx_filter")}
          options={["all", ...kinds]}
          value={active}
          onChange={(next) => {
            setKind(next);
            setOpen(false);
          }}
          format={(one) => t(`ticker.tx_kind_${one}`)}
        />
      ) : null}
      {mobile ? (
        <div className="tk-stack tk-tx">
          {shown.map(({ tx, at: index }) => (
            <div className="tk-stack-card" key={key(tx, index)}>
              <p className="tk-stack-title">
                <span className={tone(tx)}>{kindOf(tx)}</span>
                {" · "}
                {calendarDay(tx.date, lang)}
              </p>
              <Line label={count} value={quantity(tx)} />
              <Line label={t("ticker.tx_col_price")} value={price(tx)} />
              {today(tx, index) ? (
                <Line
                  label={t("ticker.tx_split_today")}
                  value={today(tx, index) as string}
                />
              ) : null}
              <Line
                label={t("ticker.tx_col_change")}
                value={change(index)}
                className={changeTone(index)}
              />
              <Line label={t("ticker.tx_col_fee")} value={fee(tx)} />
              <Line label={t("ticker.tx_col_amount")} value={amount(tx)} />
              <Line label={t("ticker.tx_col_broker")} value={broker(tx)} />
            </div>
          ))}
        </div>
      ) : (
        <Scroll>
          <table className="tk-table tk-tx">
            <thead>
              <tr>
                <th>{t("ticker.tx_col_date")}</th>
                <th>{t("ticker.tx_col_type")}</th>
                <th className="tk-tx-num">{count}</th>
                <th className="tk-tx-num">{t("ticker.tx_col_price")}</th>
                <th className="tk-tx-num">{t("ticker.tx_col_change")}</th>
                <th className="tk-tx-num">{t("ticker.tx_col_fee")}</th>
                {/* One currency down the column, so the header names it. */}
                <th className="tk-tx-num">
                  {base
                    ? `${t("ticker.tx_col_amount")} (${base})`
                    : t("ticker.tx_col_amount")}
                </th>
                <th>{t("ticker.tx_col_broker")}</th>
              </tr>
            </thead>
            <tbody>
              {shown.map(({ tx, at: index }) => (
                <tr key={key(tx, index)}>
                  <td>{calendarDay(tx.date, lang)}</td>
                  <td className={tone(tx)}>{kindOf(tx)}</td>
                  <td className="tk-tx-num">{quantity(tx)}</td>
                  <td className="tk-tx-num">
                    {price(tx)}
                    {today(tx, index) ? (
                      <small className="tk-tx-today">
                        {t("ticker.tx_split_today")} {today(tx, index)}
                      </small>
                    ) : null}
                  </td>
                  <td className={changeTone(index)}>{change(index)}</td>
                  <td className="tk-tx-num">{fee(tx)}</td>
                  <td className="tk-tx-num">{amount(tx)}</td>
                  <td>{broker(tx)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scroll>
      )}
      {wanted.length > FOLD_ROWS ? (
        <button
          type="button"
          className="ag-btn tk-show-more"
          aria-expanded={open}
          onClick={() => setOpen((was) => !was)}
        >
          {open ? t("ticker.tx_hide") : t("ticker.tx_show", { n: wanted.length })}
        </button>
      ) : null}
      {returns.size ? <Note>{t("ticker.tx_change_help")}</Note> : null}
      {data.total > rows.length ? (
        <Note>{t("ticker.tx_cut", { n: rows.length, total: data.total })}</Note>
      ) : null}
      {sum.unconverted ? (
        <Note>{t("ticker.tx_unconverted", { n: sum.unconverted })}</Note>
      ) : null}
    </>
  );
}

function Line({
  label,
  value,
  className,
}: {
  label: string;
  value: string;
  className?: string;
}) {
  return (
    <p className="tk-stack-line">
      <span>{label}</span>
      <span className={className}>{value}</span>
    </p>
  );
}
