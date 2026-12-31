/**
 * The daily-glance cut of the Portfolio page: the headline figures, the
 * today / 1 week / 1 month deltas, and the movers card.
 *
 * One query behind both cards (`useBook`, called by the page), on purpose:
 * they read the same price burst — if the prices are gone, neither card has
 * anything to say, and letting them fail apart would put a movers table beside
 * an empty glance.
 *
 * The headline figures are two rows that add up: injected + total gain =
 * value, then realised + unrealised = total gain beside the IRR and the TWR.
 * A cost / value / unrealised / realised row never said how much had been put
 * in. The delta tiles lead with money and chip the percentage.
 */

import { useState, type ReactNode } from "react";
import { get } from "../../shell/api";
import { useApi, type Query } from "../../shell/useApi";
import { Skeleton } from "../../shell/Layout";
import { useT, useLang } from "../../shell/i18n";
import { useCurrency } from "../../shell/session";
import { among, useKept } from "../../shell/viewMemory";
import { Chip, Kpi, KpiGrid, chipFor } from "../../ui/Kpi";
import { DenseRows, Responsive } from "../../ui/Rows";
import { Card, CardQuery, CardTitle, Note } from "./ui";
import { plain, priceDigits } from "./format";
import { AverageTile, SPARK_WINDOW, SparkMore } from "./Spark";
import { Segmented } from "../../ui/Segmented";
import type {
  CloseRow,
  Closes,
  History,
  MarketStatus,
  Mover,
  Movers,
  Performance,
  Position,
  Positions,
  Summary,
  Transactions,
} from "./types";
import { decimal, money, percent, price } from "../../shell/format";
import { TickerCell, useTickerProfile } from "../../shell/tickers";
import { currencySymbol } from "../ticker/format";
import { custodyText } from "../portfolio/format";
import { quotedTime } from "./liveDay";

/** The windows the card offers, and the labels its range selector uses. */
const WINDOWS = [
  { key: "day", label: "home.market_window_day", tile: "home.today" },
  { key: "week", label: "home.market_window_week", tile: "home.one_week" },
  { key: "month", label: "home.market_window_month", tile: "home.one_month" },
] as const;

type WindowKey = (typeof WINDOWS)[number]["key"];

export type Book = {
  summary: Summary;
  performance: Performance;
  positions: Positions;
  movers: Record<WindowKey, Movers>;
  /**
   * Whether the day figure is live. Null when the clock could not be read —
   * the figures are still worth showing, the caveat under them is not worth
   * failing the card for.
   */
  market: MarketStatus | null;
  /**
   * The chart's days and the 20-day mean's, in the same burst as `summary` so
   * the line ends on the value the tile prints — the server prices both off
   * one download, but only for requests that reach it inside the same one.
   * Null when it failed: the sparkline fails to nothing, never the card.
   */
  history: History | null;
};

/**
 * The book behind the glance and the movers, fetched once for both.
 *
 * Called by the page rather than by either card, because each is a card of its
 * own now and may be hidden, moved or drawn alone. `enabled` false — both
 * cards put away — answers null without a request.
 */
export function useBook(nonce: number, enabled: boolean): Query<Book | null> {
  return useApi<Book | null>(async () => {
    if (!enabled) return null;
    const [summary, performance, positions, day, week, month, market, history] =
      await Promise.all([
        get<Summary>("/portfolio/summary"),
        get("/portfolio/performance"),
        get("/portfolio/positions"),
        // Every name that moved, not the server's cut: the card draws them
        // all, and its filters and sorts never need another trip.
        get<Movers>("/movers", { window: "day", all: "true" }),
        get<Movers>("/movers", { window: "week", all: "true" }),
        get<Movers>("/movers", { window: "month", all: "true" }),
        // A table of exchange hours and a clock — no account, no fetch. It
        // only decides a caption, so it must never take the card down with it.
        get<MarketStatus>("/market/status").catch(() => null),
        get<History>("/portfolio/history", {
          window: SPARK_WINDOW,
          index: "true",
        }).catch(() => null),
      ]);
    return {
      summary,
      performance,
      positions,
      movers: { day, week, month },
      market,
      history,
    };
  }, [nonce, enabled]);
}

export function Glance({
  query,
  ledger,
}: {
  query: Query<Book | null>;
  ledger: Query<Transactions>;
}) {
  const t = useT();

  // The ledger read is shared with the recent-transactions strip; here it only
  // answers one question — whether a book with nothing open ever had anything
  // in it. A brand-new account gets the first-run cards, which another pass owns.
  const everTraded = ledger.state === "loaded" && ledger.data.total > 0;

  return (
    // No heading over the failure, deliberately: "Portfolio" goes up only once
    // the book is known to have something in it, and a query that failed has
    // not answered that.
    <CardQuery
      query={query}
      note={t("home.data_unavailable")}
      skeleton={<Skeleton shape="kpis" rows={4} />}
    >
      {(book) => {
        if (!book) return null;
        if (book.summary.positions === 0) {
          // Every position closed: the heading still goes up — the book has a
          // history — and so does the demo caption, because an example book
          // whose lots were all sold is still an example book.
          return everTraded ? (
            <section className="hm-section">
              <h2 className="hm-h2">{plain(t("home.portfolio_title"))}</h2>
              {book.summary.demo ? <Note>{t("home.demo_caption")}</Note> : null}
              <Note>{t("home.no_open_positions")}</Note>
            </section>
          ) : null;
        }
        return (
          <section className="hm-section">
            <h2 className="hm-h2">{plain(t("home.portfolio_title"))}</h2>
            <GlanceCard book={book} />
          </section>
        );
      }}
    </CardQuery>
  );
}

/**
 * The movers as a card of their own, over the same book as the glance.
 *
 * A failed book is the glance's to report when both are on the page; drawn
 * alone, this card says so under its own heading instead of vanishing.
 */
export function MoversSlot({
  query,
  alone,
}: {
  query: Query<Book | null>;
  /** The glance is not on the page to carry a failure. */
  alone: boolean;
}) {
  const t = useT();
  if (query.state === "failed" && !alone) return null;
  return (
    <CardQuery
      query={query}
      note={t("home.data_unavailable")}
      title={plain(t("home.movers_title"))}
      skeleton={<Skeleton shape="table" rows={4} />}
    >
      {(book) =>
        book && book.summary.positions > 0 ? (
          <MoversCard movers={book.movers} positions={book.positions.positions} />
        ) : null
      }
    </CardQuery>
  );
}

function GlanceCard({ book }: { book: Book }) {
  const t = useT();
  const lang = useLang();
  const currency = useCurrency();
  const { summary, performance } = book;
  const na = t("home.na");

  // Not one position priced. The rows still carry their ledger cost, so
  // summing them against an empty market value would render an intact book at
  // a confident zero and chip it at -100% — a throttled quote burst reading as
  // a wiped-out portfolio. Say the prices are missing instead.
  if (summary.unpriced >= summary.positions) {
    return (
      <Card>
        <Note>{t("home.prices_unavailable")}</Note>
      </Card>
    );
  }

  const realized = summary.realized ?? 0;
  const paid = money(summary.cost, { currency, lang }) ?? na;
  // The row sets the value beside everything that went in, so a name with no
  // price stands in it at what it cost, as the value history carries it.
  // Leaving it out put a 28k "value today" beside 111k injected one
  // throttled morning. Its gain is unknown, so the unsold tile still skips it.
  const worth = summary.value + (summary.unpriced_cost ?? 0);
  const kept = summary.stale?.length ?? 0;
  const total = realized + summary.pnl;
  const totalPct =
    performance.injected && performance.injected > 0
      ? total / performance.injected
      : null;
  // Shut means shut: a pre/after-hours quote is live data and keeps its colour,
  // which is the distinction `/market/status` draws between `us_open` and
  // `us_extended`. `note` is null while the session is open — nothing to say.
  const note = book.market?.note ?? null;
  const stale = note === "market_closed";
  const unpriced = Math.max(summary.unpriced, book.movers.day.unpriced ?? 0);
  return (
    <>
      <Card>
        {/* The worse of the two counts: the price pass can miss a name, and the
            basket can additionally lose one whose currency has no FX path. A
            book reported as whole while a third of it was left out is the same
            lie as a wrong total. */}
        {unpriced > 0 ? (
          <Note>
            {t("home.unpriced_note", { n: unpriced, total: summary.positions })}
          </Note>
        ) : null}
        {kept > 0 ? (
          <Note>{t("home.stale_note", { n: kept, total: summary.positions })}</Note>
        ) : null}
        <KpiGrid>
          {WINDOWS.map(({ key, tile }) => {
            // `basket: null` means the price history does not reach back over the
            // window. That is "we cannot say", not "the book was flat".
            const { basket, amount, base } = book.movers[key];
            const figure = percent(basket, { lang, digits: 2, signed: "always" });
            // Money leads and the percentage chips it. Printing the fraction in
            // both slots states one fact twice and leaves out the one a reader
            // came for: how much moved.
            const cash = money(amount, {
              currency: base || currency,
              lang,
              signed: "always",
            });
            // The day's breadth under its figure: a book down 0.7 % with 8
            // names up and 19 down is a different day from one held down by
            // a single name. Not before the US open: a premarket row reads
            // yesterday's session with the premarket on top, while this
            // figure counts the premarket alone, so the count would describe
            // another day than the one it sits under.
            const { gainers, losers, positions, waiting = 0 } = book.movers.day;
            const early = [...gainers, ...losers].some((row) => row.premarket);
            // Every held name has a place in the count: one the quotes have
            // not reached yet is said to be waiting, not left out — a cold
            // board once read "1 up · 6 down" over a 47-name book.
            const flat = Math.max(
              0,
              positions -
                (book.movers.day.unpriced ?? 0) -
                waiting -
                gainers.length -
                losers.length,
            );
            const tally =
              key === "day" &&
              !early &&
              gainers.length + losers.length + waiting > 0 ? (
                <MoverTally
                  up={gainers.length}
                  down={losers.length}
                  waiting={waiting}
                  flat={flat}
                />
              ) : undefined;
            return (
              <Kpi
                key={key}
                label={t(tile)}
                value={cash ?? figure ?? na}
                chip={chipFor(basket, figure, key === "day" && stale)}
                note={tally}
              />
            );
          })}
          <AverageTile history={book.history} />
        </KpiGrid>
        <SparkMore history={book.history} />
      </Card>
      <Card>
        {/* Two rows that add up. The first is the money: what went in, what
            it is worth, and the gain between them — value less injected to the
            cent, both sides coming off the same ledger replay. The second
            splits that gain into its realised and unrealised halves, then
            says what it is a year, both ways. */}
        <KpiGrid>
          <Kpi
            label={t("portfolio.series_injected")}
            value={money(performance.injected, { currency, lang }) ?? na}
            help={t("portfolio.overview_injected_help")}
          />
          <Kpi
            label={t("home.market_value")}
            value={money(worth, { currency, lang }) ?? na}
            help={t("portfolio.market_value_help")}
          />
          {/* The chip is the gain over the money put in — the figure the
              Portfolio overview chips its value with. */}
          <Kpi
            label={t("home.total_gain")}
            value={money(total, { currency, lang, signed: "always" }) ?? na}
            // The sum itself, in the reader's figures: the one sentence that
            // makes "gain" mean "value less what went in".
            help={t("home.total_gain_help", {
              value: money(worth, { currency, lang }) ?? na,
              injected: money(performance.injected, { currency, lang }) ?? na,
              gain: money(total, { currency, lang, signed: "always" }) ?? na,
            })}
            chip={chipFor(
              total,
              percent(totalPct, { lang, signed: "always", digits: 1 }),
            )}
          />
        </KpiGrid>
        <KpiGrid>
          {/* The book's own FIFO result and deliberately not the tax report's:
              `/portfolio/tax` replays in the *jurisdiction's* currency under its
              own matching rule. A book that has never sold sends null ("no
              sale" is not "broke even"): the tile reads +0 and draws no chip. */}
          <Kpi
            label={t("home.realised_pl")}
            value={money(realized, { currency, lang, signed: "always" }) ?? na}
            help={t("home.realised_pl_help")}
            chip={
              summary.realized === null
                ? null
                : chipFor(
                    summary.realized,
                    percent(
                      summary.realized_cost
                        ? summary.realized / summary.realized_cost
                        : null,
                      { lang, signed: "always", digits: 1 },
                    ),
                  )
            }
          />
          <Kpi
            label={t("home.unrealised_pl")}
            value={money(summary.pnl, { currency, lang, signed: "always" }) ?? na}
            chip={chipFor(
              summary.pnl_pct,
              percent(summary.pnl_pct, { lang, signed: "always", digits: 1 }),
            )}
            help={t("home.unrealised_pl_help", { paid })}
            // What the chip is measured on, as a phrase rather than a term:
            // "cost basis" was the one figure here nobody could place.
            note={t("home.unrealised_paid_note", { paid })}
          />
          {/* The pair that belongs together: the IRR leaves the timing of the
              money in, the TWR strips it out. Neither stands in for the other. */}
          <Kpi
            label={t("home.irr_annualised")}
            value={
              percent(performance.irr, { lang, signed: "always", digits: 1 }) ?? na
            }
            help={t("portfolio.mwr_help")}
            note={
              performance.irr_annualised === false
                ? t("home.young_note", { note: t("home.irr_note") })
                : t("home.irr_note")
            }
          />
          <Kpi
            label={t("home.twr_annualised")}
            value={
              percent(performance.twr_annualised, {
                lang,
                signed: "always",
                digits: 1,
              }) ?? na
            }
            help={t("portfolio.twr_return_help")}
            note={
              performance.twr_is_annual === false
                ? t("home.young_note", { note: t("home.twr_note") })
                : t("home.twr_note")
            }
          />
        </KpiGrid>
        {/* Every figure above is invented while the example book is loaded, and
            a reader who seeded it one session ago will not remember. The tiles
            are not dressed differently — they are the real component, showing a
            book that is not. */}
        {summary.demo ? <Note>{t("home.demo_caption")}</Note> : null}
      </Card>
    </>
  );
}

/** Which names the movers card lists: both sides, or one. */
const SIDES = [
  { key: "all", label: "home.movers_side_all" },
  { key: "up", label: "home.movers_side_up" },
  { key: "down", label: "home.movers_side_down" },
] as const;

type Side = (typeof SIDES)[number]["key"];

/** Whose names the movers card lists: the book's, the watchlist's, or both. */
const SCOPES = [
  { key: "all", label: "home.movers_scope_all" },
  { key: "book", label: "home.movers_scope_book" },
  { key: "watch", label: "home.movers_scope_watch" },
] as const;

type Scope = (typeof SCOPES)[number]["key"];

/**
 * A mover row, or a watchlist name the book does not hold: that one carries
 * its last close, since there is no position to price it from.
 */
export type MoverRow = Mover & { watched?: boolean; close?: number | null };

/** Sessions in a week, read off the month of closes a watchlist row carries. */
const WEEK_BARS = 5;

/**
 * The watchlist names the book does not hold, as movers over `range`.
 *
 * Off `/home/closes`, the rows the Watchlist card prints, so the two cards
 * agree on a name: the day close-to-close (the quote's move where the market
 * is shut), the week five sessions back, the month 21. In the name's own
 * currency — there is no position to value it in the reader's. A held name is
 * left to the book's row, which is measured on the money.
 */
export function watchMovers(
  rows: CloseRow[],
  range: WindowKey,
  held: Set<string>,
): { gainers: MoverRow[]; losers: MoverRow[]; still: number } {
  const out: MoverRow[] = [];
  let still = 0;
  for (const row of rows) {
    if (held.has(row.ticker.toUpperCase())) continue;
    const pct = watchPct(row, range);
    if (pct === null || pct === 0) {
      still += 1;
      continue;
    }
    out.push({
      ticker: row.ticker,
      pct,
      active: range === "day" ? row.active : null,
      watched: true,
      close: row.close ?? null,
    });
  }
  return {
    gainers: out.filter((row) => row.pct > 0).sort((a, b) => b.pct - a.pct),
    losers: out.filter((row) => row.pct < 0).sort((a, b) => a.pct - b.pct),
    still,
  };
}

function watchPct(row: CloseRow, range: WindowKey): number | null {
  const value =
    range === "day"
      ? row.pct
      : range === "month"
        ? row.month_pct
        : weekMove(row.spark ?? []);
  return value === null || value === undefined || !Number.isFinite(value)
    ? null
    : value;
}

function weekMove(closes: number[]): number | null {
  if (closes.length <= WEEK_BARS) return null;
  const start = closes[closes.length - 1 - WEEK_BARS];
  const last = closes[closes.length - 1];
  return start && last !== undefined ? last / start - 1 : null;
}

/** Two sides put together, each strongest first again. */
function joinSides(
  a: { gainers: MoverRow[]; losers: MoverRow[] },
  b: { gainers: MoverRow[]; losers: MoverRow[] },
): { gainers: MoverRow[]; losers: MoverRow[] } {
  return {
    gainers: [...a.gainers, ...b.gainers].sort((x, y) => y.pct - x.pct),
    losers: [...a.losers, ...b.losers].sort((x, y) => x.pct - y.pct),
  };
}

/** What the rows are ranked on: the money a name moved, or its percentage. */
export type SortBy = "money" | "pct";
const SORT_BY: readonly SortBy[] = ["money", "pct"];

/**
 * What a premarket row's figure covers: the last session with the premarket
 * on top, as the server sends it, or the premarket alone.
 */
type Basis = "session" | "pre";

const BASIS = "hm.movers.basis";

function rememberedBasis(): Basis {
  try {
    if (window.localStorage.getItem(BASIS) === "pre") return "pre";
  } catch {
    // Storage blocked: the default is a fine answer.
  }
  return "session";
}

function rememberBasis(value: Basis) {
  try {
    window.localStorage.setItem(BASIS, value);
  } catch {
    // Not kept: the pick still holds for this visit.
  }
}

/**
 * Every open position that moved over the selected window, up and down.
 *
 * All three windows come back with the page: picking a range is then a choice
 * between things already in hand, and the card's own gate needs all three
 * anyway — a flat day still deserves the card when the week moved.
 *
 * Nothing is cut. This is the card a reader checks through the day to see
 * what went up and what went down, so every name is on it, ranked on the
 * percentage by default — how hard each name moved, whatever its size — with
 * the money one press away, and a side filter for "just the losers".
 */
function MoversCard({
  movers,
  positions,
}: {
  movers: Record<WindowKey, Movers>;
  positions: Position[];
}) {
  const t = useT();
  const lang = useLang();
  const currency = useCurrency();
  const [range, setRange] = useKept<WindowKey>(
    "home.glance.range",
    "day",
    among(WINDOWS.map(({ key }) => key)),
  );
  const [side, setSide] = useKept<Side>(
    "home.glance.side",
    "all",
    among(SIDES.map(({ key }) => key)),
  );
  const [sort, setSort] = useKept<SortBy>("home.glance.sort", "pct", among(SORT_BY));
  const [scope, setScope] = useKept<Scope>(
    "home.glance.scope",
    "all",
    among(SCOPES.map(({ key }) => key)),
  );
  const [basis, setBasis] = useState<Basis>(rememberedBasis);
  // Asked whenever the watchlist is in view, which is by default. The same
  // read the Watchlist card makes, cached server side, so the two never
  // disagree on a name; "Cartera" alone skips it.
  const watching = scope !== "book";
  const closes = useApi<CloseRow[] | null>(
    async () => (watching ? (await get<Closes>("/home/closes")).rows : null),
    [watching],
  );
  const moved = WINDOWS.some(
    ({ key }) => movers[key].gainers.length > 0 || movers[key].losers.length > 0,
  );
  if (!moved) return null;

  const held = new Map(positions.map((position) => [position.ticker, position]));
  const picked = movers[range];
  const stamp = quotedTime(movers.day.quoted_at, lang);
  // The choice exists only while something is quoting before the bell; the
  // rest of the day there is one reading and a remembered "pre" sleeps.
  const early =
    scope !== "watch" &&
    range === "day" &&
    [...picked.gainers, ...picked.losers].some((row) => row.pre_pct != null);
  const alone = early && basis === "pre";
  const book = alone ? preOnly(picked) : picked;
  const watch =
    watching && closes.state === "loaded" && closes.data
      ? watchMovers(
          closes.data,
          range,
          new Set(positions.map((position) => position.ticker.toUpperCase())),
        )
      : null;
  const empty = { gainers: [] as MoverRow[], losers: [] as MoverRow[] };
  const { gainers, losers }: { gainers: MoverRow[]; losers: MoverRow[] } =
    scope === "book"
      ? book
      : scope === "watch"
        ? (watch ?? empty)
        : joinSides(book, watch ?? empty);
  const worth = (row: Mover) =>
    moveMoney(row.pct, atQuote(held.get(row.ticker)?.value, row));
  const shown = moverSides(
    { gainers, losers },
    scope === "watch" ? "pct" : sort,
    worth,
  );
  // The server leaves out a name whose move is exactly zero or unmeasurable
  // (no price, no FX path): "all" must not read as every position when it is
  // not. "Pre only" also leaves out every name whose market is shut.
  const bookStill = Math.max(
    0,
    picked.positions - book.gainers.length - book.losers.length,
  );
  const still =
    (scope !== "watch" ? bookStill : 0) + (scope !== "book" ? (watch?.still ?? 0) : 0);
  // The watchlist still on its way, or not to be had: the book's rows stand
  // ("all"), and a line says where the rest is.
  const pending = watching && closes.state === "loading";
  const missing = watching && closes.state === "failed";
  const sides = [
    side !== "down" ? (
      <MoverTable
        key="up"
        label={t("home.gainers")}
        rows={shown.gainers}
        held={held}
        worth={worth}
        range={range}
        tagWatched={scope === "all"}
      />
    ) : null,
    side !== "up" ? (
      <MoverTable
        key="down"
        label={t("home.losers")}
        rows={shown.losers}
        held={held}
        worth={worth}
        range={range}
        tagWatched={scope === "all"}
      />
    ) : null,
  ];
  return (
    <Card>
      <div className="hm-card-head">
        <CardTitle>{plain(t("home.movers_title"))}</CardTitle>
        <Segmented
          label={t("home.movers_range")}
          items={WINDOWS.map(({ key, label }) => ({ id: key, label: t(label) }))}
          value={range}
          onPick={setRange}
        />
      </div>
      {pending && scope === "watch" ? null : (
        <MoverTally up={gainers.length} down={losers.length} />
      )}
      <div className="hm-mv-tools">
        <Segmented
          label={t("home.movers_scope")}
          items={SCOPES.map(({ key, label }) => ({ id: key, label: t(label) }))}
          value={scope}
          onPick={setScope}
        />
        <Segmented
          label={t("home.movers_side")}
          items={SIDES.map(({ key, label }) => ({ id: key, label: t(label) }))}
          value={side}
          onPick={setSide}
        />
        {/* The watchlist alone has no money to rank on: no position. */}
        {scope === "watch" ? null : (
          <Segmented
            label={t("home.movers_sort")}
            items={[
              {
                id: "money" as const,
                label:
                  currencySymbol(picked.base || currency).trim() ||
                  t("home.col_amount"),
              },
              { id: "pct" as const, label: "%" },
            ]}
            value={sort}
            onPick={setSort}
          />
        )}
        {early ? (
          <Segmented
            label={t("home.movers_basis")}
            items={[
              { id: "session" as const, label: t("home.movers_basis_session") },
              { id: "pre" as const, label: t("home.movers_basis_pre") },
            ]}
            value={basis}
            onPick={(value) => {
              setBasis(value);
              rememberBasis(value);
            }}
          />
        ) : null}
      </div>
      {pending && scope === "watch" ? (
        <Skeleton shape="table" rows={4} />
      ) : (
        <div className={side === "all" ? "hm-split hm-split-tables" : "hm-mv-one"}>
          {sides}
        </div>
      )}
      {pending && scope === "all" ? (
        <p className="hm-caption">{t("home.movers_watch_loading")}</p>
      ) : missing ? (
        <p className="hm-caption">{t("home.movers_watch_failed")}</p>
      ) : null}
      {alone ? (
        <p className="hm-caption">{t("home.movers_pre_only")}</p>
      ) : [...shown.gainers, ...shown.losers].some((row) => row.premarket) ? (
        <p className="hm-caption">{t("home.movers_premarket")}</p>
      ) : null}
      <p className="hm-caption">
        {[
          scope !== "watch" ? t("home.movers_money_note") : null,
          range === "day" && stamp ? t("home.movers_updated", { time: stamp }) : null,
          still > 0
            ? t(alone ? "home.movers_idle" : "home.movers_still", { n: still })
            : null,
        ]
          .filter(Boolean)
          .join(" · ")}
      </p>
    </Card>
  );
}

/**
 * How many names went up and how many down, over the whole book: 30 down and
 * 5 up is a different day from 5 down and 30 up, whatever the biggest did.
 * The bar is the same count at a glance; the text carries it.
 */
export function MoverTally({
  up,
  down,
  waiting = 0,
  flat = 0,
}: {
  up: number;
  down: number;
  /** Names whose quote has not come in yet: no day move to count. */
  waiting?: number;
  /** Names priced today that did not move. */
  flat?: number;
}) {
  const t = useT();
  const rest = waiting + flat;
  const total = up + down + rest;
  return (
    <div className="hm-tally">
      <p className="hm-tally-text">
        <span className="hm-tally-up">{t("home.movers_up", { n: up })}</span>
        <span aria-hidden="true"> · </span>
        <span className="hm-tally-down">{t("home.movers_down", { n: down })}</span>
        {waiting > 0 ? (
          <>
            <span aria-hidden="true"> · </span>
            <span>{t("home.movers_waiting", { n: waiting })}</span>
          </>
        ) : null}
        {flat > 0 ? (
          <>
            <span aria-hidden="true"> · </span>
            <span>{t("home.movers_flat", { n: flat })}</span>
          </>
        ) : null}
      </p>
      {total > 0 ? (
        <div className="hm-tally-bar" aria-hidden="true">
          {up > 0 ? (
            <span className="hm-tally-bar-up" style={{ flexGrow: up }} />
          ) : null}
          {down > 0 ? (
            <span className="hm-tally-bar-down" style={{ flexGrow: down }} />
          ) : null}
          {rest > 0 ? (
            <span className="hm-tally-bar-rest" style={{ flexGrow: rest }} />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/**
 * What a name's move over the window is worth in money, at today's holding:
 * its value now less its value at the window's start, `value·pct/(1+pct)`.
 *
 * Today's quantities on purpose — the same basket the server ranks the names
 * on — so a name bought mid-week carries the week's move as if held all
 * week, and the rows do not add up to the book's own figure, which follows
 * the money as it came in. The card's caption says so. Null without a value.
 */
export function moveMoney(
  pct: number,
  value: number | null | undefined,
): number | null {
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  if (!Number.isFinite(pct) || pct <= -1) return null;
  return (value * pct) / (1 + pct);
}

/**
 * A figure taken at the regular close, moved to the price a premarket row's
 * move runs to. A position's value and price are the last close until the
 * bell; a move measured to the premarket print is worth money on the value at
 * that print, and reads beside that price. Untouched on every other row.
 */
export function atQuote(
  amount: number | null | undefined,
  row: Pick<Mover, "pre_pct">,
): number | null | undefined {
  if (amount === null || amount === undefined || row.pre_pct == null) return amount;
  return amount * (1 + row.pre_pct);
}

/**
 * The day's rows as what is moving right now, before the US open: a name in
 * premarket by its premarket alone, a name whose own market is open (Europe
 * mid-morning, crypto always) by the session it is in, and nothing for a name
 * whose market is shut — its figure is a session already over.
 *
 * The server split the sides on the compounded figure, so they are split
 * again here: up 2 % yesterday and down 1 % this morning is a loser now.
 */
export function preOnly(movers: Pick<Movers, "gainers" | "losers">): {
  gainers: Mover[];
  losers: Mover[];
} {
  const rows: Mover[] = [];
  for (const row of [...movers.gainers, ...movers.losers]) {
    if (row.pre_pct != null) rows.push({ ...row, pct: row.pre_pct, premarket: false });
    else if (row.in_session) rows.push(row);
  }
  return {
    gainers: rows.filter((row) => row.pct > 0).sort((a, b) => b.pct - a.pct),
    losers: rows.filter((row) => row.pct < 0).sort((a, b) => a.pct - b.pct),
  };
}

/**
 * The rows each side of the movers card draws, strongest first on both.
 *
 * Every name is drawn, so a side can run to thirty rows: the move worth
 * looking at opens each one, the biggest gain on the left and the worst loss
 * on the right (or at the top of each half, stacked on a phone), and the
 * flat names sink to the bottom. `sort` picks what "strongest" is: the
 * percentage, as the server ranks them, or the money the move was worth
 * (`worth`), a row without that figure last on its side.
 */
export function moverSides<R extends Mover>(
  movers: { gainers: R[]; losers: R[] },
  sort: SortBy = "pct",
  worth: (row: R) => number | null = () => null,
): { gainers: R[]; losers: R[] } {
  if (sort === "pct")
    return { gainers: [...movers.gainers], losers: [...movers.losers] };
  // Biggest money first: the largest gain, or the largest loss (sign flipped).
  // A watchlist name has no money: it keeps its place by percentage, after.
  const rank = (rows: R[], sign: 1 | -1) =>
    rows
      .map((row) => ({ row, money: worth(row) }))
      .sort((a, b) => {
        if (a.money === null) return b.money === null ? 0 : 1;
        if (b.money === null) return -1;
        return sign * (b.money - a.money);
      })
      .map(({ row }) => row);
  return { gainers: rank(movers.gainers, 1), losers: rank(movers.losers, -1) };
}

/**
 * A mover's chip, by sign and greyed when its market is not quoting. A
 * premarket figure keeps its colour and gets a muted word beside it, the way
 * the ticker page names the session ("Precio · preapertura").
 */
function MoveChip({
  row,
  text,
  reserve = false,
}: {
  row: Mover;
  text: string | null | undefined;
  /** Hold the tag's room on a row without it, so a column's chips line up. */
  reserve?: boolean;
}) {
  const t = useT();
  const chip = <Chip chip={chipFor(row.pct, text, row.active === false)} />;
  const pre = row.premarket || row.pre_pct != null;
  if (!pre && !reserve) return chip;
  return (
    <span className="hm-move">
      {chip}
      <span className="hm-session" aria-hidden={pre ? undefined : true}>
        <span className={pre ? undefined : "hm-session-gap"}>
          {t("home.movers_pre_tag")}
        </span>
      </span>
    </span>
  );
}

/** The money a row moved, signed and coloured like its chip. */
function MoveMoney({
  row,
  amount,
  currency,
  lang,
  na,
}: {
  row: Mover;
  amount: number | null;
  currency: string;
  lang: string;
  na: string;
}) {
  const text = money(amount, { currency, lang, signed: "always" });
  if (text === null) return <>{na}</>;
  const tone = row.active === false ? "flat" : row.pct > 0 ? "up" : "down";
  return <span className={`hm-tone-${tone}`}>{text}</span>;
}

function MoverTable({
  label,
  rows,
  held,
  worth,
  range,
  tagWatched = false,
}: {
  label: string;
  /**
   * `active` is the day window's alone: false greys the figure, because
   * outside its market's session it is the last completed one — real, not
   * moving. A week is close-to-close by construction, nothing to dim.
   */
  rows: MoverRow[];
  held: Map<string, Position>;
  worth: (row: Mover) => number | null;
  range: WindowKey;
  /** Book and watchlist on one list: say which names are only watched. */
  tagWatched?: boolean;
}) {
  const t = useT();
  const lang = useLang();
  const currency = useCurrency();
  const na = t("home.na");
  const caption = (
    <p className="hm-caption">
      {label}
      {rows.length > 0 ? ` · ${rows.length}` : ""}
    </p>
  );
  if (rows.length === 0) {
    return (
      <div>
        {caption}
        <Note>{t("home.none_moved")}</Note>
      </div>
    );
  }
  const quoted = (row: MoverRow) => {
    // A watched name's last close, bare as the Watchlist card prints it: no
    // position says which currency it trades in.
    if (row.watched)
      return decimal(row.close, { lang, digits: priceDigits(row.close) });
    const position = held.get(row.ticker);
    return price(atQuote(position?.price, row), {
      currency: position?.currency || currency,
      lang,
      digits: priceDigits(position?.price),
    });
  };
  // The total result: a name up 3 % today that is still down 30 % on what it
  // cost reads as both.
  const pnl = (row: Mover) => {
    const pct = held.get(row.ticker)?.pnl_pct;
    return { pct, text: percent(pct, { lang, signed: "always" }) };
  };
  const move = (row: Mover) => percent(row.pct, { lang, digits: 2, signed: "always" });
  // A cell a watched name has nothing for: blank, not "n/a" — nothing is
  // missing, there is no position.
  const own = (row: MoverRow, text: ReactNode) => (row.watched ? "" : (text ?? na));
  const tagged = rows.some((row) => row.premarket || row.pre_pct != null);
  return (
    <div>
      {caption}
      {/* The Positions tab's columns on a desk, the move swapped in for its
          "today". On a phone the move is the pill by the symbol — it is what
          this card is for — and the total result goes small under the value. */}
      <Responsive
        wide={
          <table className="hm-table">
            <thead>
              <tr>
                <th>{t("home.col_ticker")}</th>
                <th className="hm-num">{t("home.col_price")}</th>
                <th className="hm-num">{t("home.col_value")}</th>
                <th className="hm-num">{t("home.col_weight")}</th>
                <th className="hm-num">
                  {t(WINDOWS.find(({ key }) => key === range)!.tile)}
                </th>
                <th className="hm-num">{t("portfolio.col_total_pl")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const position = held.get(row.ticker);
                const total = pnl(row);
                return (
                  <tr key={row.ticker}>
                    <td>
                      {/* Symbol alone: six columns in half a card have no
                      room for a name. */}
                      <TickerCell
                        className="hm-ticker"
                        ticker={row.ticker}
                        name={false}
                      />
                      {tagWatched && row.watched ? (
                        <span className="hm-session">
                          {" "}
                          {t("home.movers_watch_tag")}
                        </span>
                      ) : null}
                    </td>
                    {/* In the currency the name trades in — a share price is
                    quoted by its own market, unlike the value beside it. */}
                    <td className="hm-num">{quoted(row) ?? na}</td>
                    <td className="hm-num">
                      {own(row, money(position?.value, { currency, lang }))}
                    </td>
                    <td className="hm-num">
                      {own(row, percent(position?.weight, { lang, digits: 1 }))}
                    </td>
                    {/* Amount and percentage of the move in one cell, as the
                    Positions tab's "today" column has them. */}
                    <td className="hm-num">
                      <span className="hm-pair">
                        {row.watched ? null : (
                          <MoveMoney
                            row={row}
                            amount={worth(row)}
                            currency={currency}
                            lang={lang}
                            na={na}
                          />
                        )}
                        <MoveChip row={row} text={move(row)} reserve={tagged} />
                      </span>
                    </td>
                    <td className="hm-num">
                      {own(
                        row,
                        total.text === null ? null : (
                          <Chip chip={chipFor(total.pct, total.text)} />
                        ),
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        }
        narrow={
          <DenseRows
            rows={rows}
            rowKey={(row) => row.ticker}
            spec={{
              ticker: (row) => row.ticker,
              badge: (row) => <MoveChip row={row} text={move(row)} />,
              value: (row) =>
                row.watched
                  ? quoted(row)
                  : money(held.get(row.ticker)?.value, { currency, lang }),
              delta: (row) =>
                row.watched ? null : (
                  <MoveTail row={row} amount={worth(row)} pnl={pnl(row)} />
                ),
              sub: (row) => {
                if (row.watched)
                  return [
                    <CompanyName key="name" ticker={row.ticker} />,
                    tagWatched ? t("home.movers_watch_tag") : null,
                  ];
                const position = held.get(row.ticker);
                return [
                  quoted(row),
                  percent(position?.weight, { lang, digits: 1 }),
                  position ? custodyText(position.custody, t, lang, false) : null,
                ];
              },
            }}
          />
        }
      />
    </div>
  );
}

/** A watched name's company, from the profile the row's logo already reads. */
function CompanyName({ ticker }: { ticker: string }) {
  const profile = useTickerProfile(ticker);
  const name = profile?.name;
  return name && name.toUpperCase() !== (profile?.symbol || ticker).toUpperCase() ? (
    <>{name}</>
  ) : null;
}

/**
 * A phone row's second figure, small under the value: the money the move was
 * worth, coloured by the move, then the total result labelled "P/L" and
 * coloured by its own sign — a name up today can still be down on its cost.
 */
function MoveTail({
  row,
  amount,
  pnl,
}: {
  row: Mover;
  amount: number | null;
  pnl: { pct: number | null | undefined; text: string | null };
}) {
  const t = useT();
  const lang = useLang();
  const currency = useCurrency();
  const cash = money(amount, { currency, lang, signed: "always" });
  const tone = row.active === false ? "flat" : row.pct > 0 ? "up" : "down";
  const total =
    pnl.text === null || pnl.pct == null ? null : (
      <span className={`hm-tone-${pnl.pct > 0 ? "up" : pnl.pct < 0 ? "down" : "flat"}`}>
        {t("portfolio.chip_pl", { pct: pnl.text })}
      </span>
    );
  if (cash === null) return total;
  return (
    <span className="hm-move">
      <span className={`hm-tone-${tone}`}>{cash}</span>
      {total ? (
        <>
          <span aria-hidden="true">·</span>
          {total}
        </>
      ) : null}
    </span>
  );
}
