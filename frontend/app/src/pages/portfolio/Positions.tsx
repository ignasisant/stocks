/**
 * Positions — what is held, what it cost, and what it is worth today.
 *
 * The two totals come from `/portfolio/summary` rather than being added up
 * here, and that matters: both sums are taken over the same rows, so a name
 * the price pass missed is out of the cost basis as well as out of the market
 * value. Summing the whole book's basis against a partial value renders an
 * intact book at -60%, which is the bug this endpoint exists to prevent.
 */

import type { ReactNode } from "react";
import { get } from "../../shell/api";
import { useApi } from "../../shell/useApi";
import { Loaded, Pending, Skeleton } from "../../shell/Layout";
import { useLang, useT } from "../../shell/i18n";
import { useCurrency } from "../../shell/session";
import type {
  Custodian,
  MarketStatus,
  Movers,
  Position as ApiPosition,
  Summary,
} from "./api";
import { among, isString, useKept } from "../../shell/viewMemory";
import { priceDigits } from "../home/format";
import { brokerName } from "./format";
import {
  Caption,
  Card,
  Chip,
  Empty,
  Figure,
  Kpis,
  Segmented,
  ShareBar,
  Signed,
  Table,
} from "./ui";
import type { Column } from "./ui";
import History from "./History";
import { moneyIn, percent, shares as formatShares } from "../../shell/format";
import { TickerCell } from "../../shell/tickers";

/** A row with the week and month moves the server now adds (null when unknown). */
type Position = ApiPosition & {
  week_pct?: number | null;
  month_pct?: number | null;
};

type Span = (typeof WINDOWS)[number][1];

/** The move a row shows over a span: the percentage, and its amount in money. */
export function spanMove(
  row: Position,
  span: Span,
): { pct: number | null; amount: number | null } {
  if (span === "day") return { pct: row.day_pct, amount: row.day };
  const pct = (span === "week" ? row.week_pct : row.month_pct) ?? null;
  if (pct === null || row.value === null || pct === -1) return { pct, amount: null };
  return { pct, amount: (row.value * pct) / (1 + pct) };
}

/** Rows held at `broker` (any custodian), or all of them for the empty string. */
export function atBroker(rows: Position[], broker: string): Position[] {
  return broker ? rows.filter((r) => r.custody.some((c) => c.broker === broker)) : rows;
}

/**
 * The three spans the book's own move is quoted over, and the label each one
 * carries. Not horizons in days: `/movers` names its own windows, and the day
 * one is close-to-close on the basket rather than a live intraday figure.
 */
const WINDOWS = [
  ["portfolio.today", "day"],
  ["portfolio.one_week", "week"],
  ["portfolio.one_month", "month"],
] as const;

/**
 * What to print under the day tiles when the figure is not a live one.
 *
 * `/market/status` decides the state and hands back a stem; the sentence is
 * this page's own, printed under the delta row. Spelled out rather than
 * templated so the catalog keys stay greppable.
 */
const MARKET_NOTES: Record<string, string> = {
  market_closed: "portfolio.market_closed_note",
  premarket: "portfolio.premarket_note",
  postmarket: "portfolio.postmarket_note",
};

/**
 * One position's custody: "Revolut", or "Revolut 60% · ClickTrade 40%" when
 * the shares sit at more than one broker.
 * `withShares: false` is the phone's shorter line under the ticker, where the
 * split would not fit and the name is the point.
 */
function custodyText(
  custody: Custodian[],
  t: (key: string) => string,
  lang: string,
  withShares = true,
): string {
  if (!custody.length) return t("portfolio.na");
  const name = (c: Custodian) => c.name || brokerName(c.broker, t);
  if (custody.length === 1 || !withShares) return custody.map(name).join(" · ");
  return custody
    .map((c) => `${name(c)} ${percent(c.share, { lang, digits: 0 }) ?? ""}`.trim())
    .join(" · ");
}

/** The realised result as a share of what those sales cost, or nothing. */
function realizedChip(summary: Summary, lang: string) {
  if (summary.realized === null || !summary.realized_cost) return null;
  const pct = summary.realized / summary.realized_cost;
  return { text: percent(pct, { lang, signed: true }) ?? "", value: pct };
}

/**
 * "Today" while the US regular session is shut: the per-row day moves summed,
 * over the book's value before them.
 *
 * The basket's close-to-close is the wrong reading then — before the open it
 * compares yesterday's close with itself and prints a flat 0% while the
 * premarket quotes are already moving. Each row's `day` is the live pre- or
 * after-hours move, or the last completed session once those windows shut,
 * which is the figure the table beside the tile shows.
 */
function closedDay(rows: Position[], value: number) {
  const moved = rows.reduce((sum, row) => sum + (row.day ?? 0), 0);
  const before = value - moved;
  return { amount: moved, basket: before ? moved / before : 0 };
}

function Positions() {
  const [span, setSpan] = useKept<Span>(
    "portfolio.positions.span",
    "day",
    among(WINDOWS.map(([, w]) => w)),
  );
  const [kept, setBroker] = useKept("portfolio.positions.broker", "", isString);
  const t = useT();
  const lang = useLang();
  const base = useCurrency();
  const money = moneyIn(lang, base);

  // Three windows, three calls, because `/movers` answers one at a time — and
  // all three read the same cached basket the Home page already asked for, so
  // the cost is three round trips rather than three price bursts.
  const query = useApi(
    () =>
      Promise.all([
        get("/portfolio/positions", { base }),
        get<Summary>("/portfolio/summary", { base }),
        // A clock and a table of exchange hours: it only decides a caption
        // and whether the day chip is greyed, so it never takes the card down.
        get<MarketStatus>("/market/status").catch(() => null),
        ...WINDOWS.map(([, window]) => get<Movers>("/movers", { base, window })),
      ]).then(([positions, summary, market, ...moves]) => ({
        positions,
        summary,
        market: market as MarketStatus | null,
        moves: moves as Movers[],
      })),
    [base],
  );

  // The rows the ledger alone can answer — who, how many, at what cost — with
  // no price in them and no network behind them. They draw while the priced
  // call above is still out, so the table is there at once and only the
  // figures that are being fetched shimmer.
  const rows = useApi(
    () => get("/portfolio/positions", { base, priced: "false" }),
    [base],
  );
  const pending = query.state === "loading";
  // A figure still on its way, or the cell it lands in.
  const priced = (cell: ReactNode): ReactNode => (pending ? <Pending /> : cell);
  const price = (row: Position) =>
    moneyIn(lang, row.currency)(row.price, { digits: priceDigits(row.price) });

  const topWeight = Math.max(
    0.0001,
    ...(rows.state === "loaded" ? rows.data.positions : []).map((r) => r.weight ?? 0),
  );

  const columns: Column<Position>[] = [
    {
      key: "ticker",
      label: t("portfolio.col_position"),
      left: true,
      sort: (row) => row.ticker,
      cell: (row) => <TickerCell className="pf-ticker" ticker={row.ticker} />,
    },
    {
      key: "shares",
      label: t("portfolio.col_shares"),
      sort: (row) => row.shares,
      // Four decimals always: a whole share and a fractional one line up in
      // the column.
      cell: (row) => <Figure value={formatShares(row.shares, { lang, fixed: true })} />,
    },
    {
      key: "price",
      label: t("portfolio.col_price"),
      sort: (row) => row.price,
      // In the currency the name trades in, as its own market quotes it: a
      // dollar share converted to euros is a price no screen anywhere shows.
      cell: (row) => priced(<Figure value={price(row)} />),
    },
    {
      key: "broker",
      label: t("portfolio.col_broker"),
      left: true,
      sort: (row) => custodyText(row.custody, t, lang),
      cell: (row) => (
        <span className="pf-muted">{custodyText(row.custody, t, lang)}</span>
      ),
    },
    {
      key: "cost",
      label: t("portfolio.cost_basis"),
      sort: (row) => row.cost,
      cell: (row) => <Figure value={money(row.cost)} />,
    },
    {
      key: "value",
      label: t("portfolio.market_value"),
      sort: (row) => row.value,
      cell: (row) => priced(<Figure value={money(row.value)} />),
    },
    {
      key: "weight",
      label: t("portfolio.col_weight"),
      sort: (row) => row.weight,
      cell: (row) =>
        priced(
          <ShareBar share={row.weight === null ? null : row.weight / topWeight}>
            <Figure value={percent(row.weight, { lang })} />
          </ShareBar>,
        ),
    },
    {
      key: "day",
      label: t(WINDOWS.find(([, w]) => w === span)![0]),
      sort: (row) => spanMove(row, span).pct,
      // Amount and percentage of the span's move in one cell. A name with no
      // live quote (its exchange is shut and it is not in a US extended
      // window) keeps its figures but greys them: that is the last session's
      // move, not today's.
      cell: (row) => {
        const move = spanMove(row, span);
        return priced(
          <span
            className={
              span !== "day" || row.market_active ? "pf-pair" : "pf-pair pf-dim"
            }
          >
            <Signed value={move.amount} text={money(move.amount, { signed: true })} />
            {move.pct === null ? null : (
              <Chip value={move.pct} text={percent(move.pct, { lang, signed: true })} />
            )}
          </span>,
        );
      },
    },
    {
      key: "pnl",
      label: t("portfolio.col_total_pl"),
      sort: (row) => row.pnl,
      // Amount and percentage of the same move belong in one cell: the
      // nominal is the headline, the percentage the reference.
      cell: (row) =>
        priced(
          <span className="pf-pair">
            <Signed value={row.pnl} text={money(row.pnl, { signed: true })} />
            {row.pnl_pct === null ? null : (
              <Chip
                value={row.pnl_pct}
                text={percent(row.pnl_pct, { lang, signed: true })}
              />
            )}
          </span>,
        ),
    },
  ];

  const table = (positions: Position[]) => (
    <Table
      columns={columns}
      rows={positions}
      rowKey={(row) => row.ticker}
      initial={{ key: pending ? "cost" : "weight", desc: true }}
      id="portfolio.positions"
      // Above the table on every width: "biggest move today" is the question
      // this list gets most, and it is asked in percent as often as in money.
      picker
      sorts={[
        {
          key: "day_pct",
          label: t("portfolio.sort_day_pct"),
          sort: (row) => spanMove(row, span).pct,
          column: "day",
        },
        {
          key: "pnl_pct",
          label: t("portfolio.sort_pnl_pct"),
          sort: (row) => row.pnl_pct,
          column: "pnl",
        },
      ]}
      // The phone's row: value and today's move on the right, the total
      // result as a pill by the symbol, price, weight and custodians on the
      // dim line.
      dense={{
        ticker: (row) => row.ticker,
        badge: (row) =>
          pending ? null : (
            <Chip
              value={row.pnl_pct}
              text={t("portfolio.chip_pl", {
                pct: percent(row.pnl_pct, { lang, signed: true }) ?? "",
              })}
            />
          ),
        value: (row) => priced(<Figure value={money(row.value)} />),
        delta: (row) =>
          priced(
            <span className={row.market_active ? undefined : "pf-dim"}>
              <Signed
                value={spanMove(row, span).pct}
                text={
                  spanMove(row, span).pct === null
                    ? null
                    : t("portfolio.chip_day", {
                        pct:
                          percent(spanMove(row, span).pct, { lang, signed: true }) ??
                          "",
                      })
                }
              />
            </span>,
          ),
        sub: (row) => [
          pending ? null : price(row),
          pending ? null : percent(row.weight, { lang }),
          custodyText(row.custody, t, lang, false),
        ],
      }}
    />
  );

  // Priced call still out, ledger rows in: the card with its table, the
  // tiles as a skeleton, and the price columns pending.
  if (pending && rows.state === "loaded" && rows.data.positions.length > 0) {
    return (
      <Card title={t("portfolio.open_positions_pl", { ccy: base })}>
        <Skeleton shape="kpis" rows={4} />
        {table(rows.data.positions)}
        <Caption>{t("portfolio.positions_caption")}</Caption>
      </Card>
    );
  }

  return (
    <Loaded query={query} skeleton={<Skeleton shape="table" rows={8} />}>
      {({ positions, summary, market, moves }) => {
        if (!positions.positions.length) {
          return (
            <Empty
              title={t("portfolio.empty_positions_title")}
              body={t("portfolio.empty_positions_body")}
              cta={{ label: t("common.cta_import"), page: "import" }}
            />
          );
        }
        // Open positions, not one of them priced. The tiles below would sum an
        // absent market value to a confident zero and chip it at -100% — a
        // throttled quote burst reading as a wiped-out book.
        const nonePriced = positions.positions.every((row) => row.value === null);
        const brokers = brokersOf(positions.positions as Position[]);
        // A kept broker the book no longer holds anything at is every broker.
        const broker = brokers.includes(kept) ? kept : "";
        return (
          <Card title={t("portfolio.open_positions_pl", { ccy: base })}>
            {nonePriced ? (
              <Caption>{t("portfolio.prices_unavailable")}</Caption>
            ) : (
              <Kpis
                items={[
                  {
                    label: t("portfolio.cost_basis"),
                    value: money(summary.cost),
                    help: t("portfolio.cost_basis_help"),
                  },
                  {
                    label: t("portfolio.market_value"),
                    value: money(summary.value),
                    help: t("portfolio.market_value_help"),
                    chip:
                      summary.pnl_pct === null
                        ? null
                        : {
                            text: t("portfolio.chip_vs_cost", {
                              pct:
                                percent(summary.pnl_pct, { lang, signed: true }) ?? "",
                            }),
                            value: summary.pnl_pct,
                          },
                  },
                  {
                    label: t("portfolio.unrealised_pl"),
                    value: money(summary.pnl, { signed: true }),
                    help: t("portfolio.unrealised_pl_help"),
                    chip:
                      summary.pnl_pct === null
                        ? null
                        : {
                            text: t("portfolio.chip_vs_cost", {
                              pct:
                                percent(summary.pnl_pct, { lang, signed: true }) ?? "",
                            }),
                            value: summary.pnl_pct,
                          },
                  },
                  // The closed side of the same book. A book that never sold
                  // reads +0 with no chip: the four-tile row keeps its
                  // shape, and the missing chip is what says no result was
                  // taken (a 0% chip would claim one).
                  {
                    label: t("portfolio.realised_pl"),
                    value: money(summary.realized ?? 0, { signed: true }),
                    chip: realizedChip(summary, lang),
                    help: t("portfolio.realised_pl_help"),
                  },
                ]}
              />
            )}
            {/* What the book itself did over three spans, in money first. A
                window the price history does not reach back over reads n/a —
                a book that could not be measured did not sit still. */}
            {nonePriced ? null : (
              <Kpis
                items={WINDOWS.map(([label], index) => {
                  const move =
                    index === 0 && market !== null && !market.us_open
                      ? closedDay(positions.positions, summary.value)
                      : moves[index];
                  return {
                    label: t(label),
                    value:
                      move?.amount === null || move === undefined
                        ? t("portfolio.na")
                        : (money(move.amount, { signed: true }) ?? t("portfolio.na")),
                    chip:
                      move?.basket === null || move === undefined
                        ? null
                        : {
                            text:
                              percent(move.basket, { lang, signed: true, digits: 2 }) ??
                              "",
                            value: move.basket,
                            // Grey only while nothing trades at all: a pre- or
                            // after-hours quote is live data, and so is its move.
                            off:
                              index === 0 &&
                              market !== null &&
                              !market.us_open &&
                              !market.us_extended,
                          },
                  };
                })}
              />
            )}
            {!nonePriced && market?.note && MARKET_NOTES[market.note] ? (
              <Caption>{t(MARKET_NOTES[market.note]!)}</Caption>
            ) : null}
            {/* Say what the tiles above leave out: the rows read n/a in the
                table, but the totals would look complete. Pointless when there
                are no tiles — the line above already says why. */}
            {summary.unpriced && !nonePriced ? (
              <Caption>
                {t("portfolio.unpriced_note", {
                  n: summary.unpriced,
                  total: summary.positions,
                })}
              </Caption>
            ) : null}
            {/* Which of those will not price by waiting: a code Yahoo does not
                know needs an alias. Shown even with no tiles — a book of bare
                broker codes is the case it exists for. */}
            {summary.unlisted?.length ? (
              <Caption>
                {t("portfolio.unlisted_note", { tickers: summary.unlisted.join(", ") })}
              </Caption>
            ) : null}
            {brokers.length > 1 ? (
              <div
                className="pf-chips"
                role="group"
                aria-label={t("portfolio.col_broker")}
              >
                {["", ...brokers].map((b) => (
                  <button
                    key={b || "all"}
                    type="button"
                    className="pf-legend-key"
                    aria-pressed={broker === b}
                    onClick={() => setBroker(b)}
                  >
                    {b ? brokerName(b, t) : t("portfolio.broker_all")}
                  </button>
                ))}
              </div>
            ) : null}
            <Segmented
              label={t("portfolio.change_over")}
              options={WINDOWS.map(([, w]) => w)}
              value={span}
              onChange={setSpan}
              format={(w) => t(WINDOWS.find(([, x]) => x === w)![0])}
            />
            {table(atBroker(positions.positions as Position[], broker))}
            <Caption>{t("portfolio.positions_caption")}</Caption>
          </Card>
        );
      }}
    </Loaded>
  );
}

function brokersOf(rows: Position[]): string[] {
  return [...new Set(rows.flatMap((r) => r.custody.map((c) => c.broker)))].sort();
}

/**
 * The tab, not just the table: the history chart is a second fetch and a slow
 * one, so it mounts beside the table rather than inside its query — a cold
 * price cache must not hold the positions back.
 */
export default function PositionsTab() {
  return (
    <>
      <Positions />
      <History />
    </>
  );
}
