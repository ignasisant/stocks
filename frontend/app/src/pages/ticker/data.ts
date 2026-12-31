/**
 * Every call this page makes, in one place, over the shell's client.
 *
 * Nothing here opens a `fetch`: `shell/api` owns the base path, the cookie and
 * the 401-means-signed-out rule, and a page that reached past it would be the
 * second place those decisions live.
 *
 * The routes are per-section on purpose. One of them is a throttled Yahoo pull
 * away from nothing, and the page shows the sections that answered rather than
 * an error over the whole thing — so each gets its own query and its own
 * failure.
 */

import type { EditPlan, PriceCheck, Transactions } from "../../api.gen";
import { get, send } from "../../shell/api";
import { findTickers, forgetSearches } from "../../shell/findTickers";
import type {
  AlertForm,
  AlertRule,
  Analysts,
  BigHolders,
  About,
  Downside,
  Levels,
  NewsFeed,
  TargetHistory,
  InsiderAftermath,
  DividendRecord,
  EarningsReaction,
  FinancialHealth,
  Margins,
  StockPay,
  OptionsView,
  AssetStats,
  Bars,
  Comparables,
  Comparison,
  CryptoCycle,
  CryptoHolding,
  CryptoPositioning,
  EntryFields,
  EntryFit,
  Financials,
  Fund,
  FundFit,
  Insiders,
  Shorts,
  Metrics,
  Dcf,
  Moat,
  Peer,
  PriceEvents,
  Profile,
  Quote,
  SearchMatch,
  TickerPosition,
  TickerSplits,
  TickerSplitsApplied,
  Trend,
  Valuation,
} from "./types";

/**
 * The path for a symbol.
 *
 * Encoded, always: a ledger keeps whatever the broker wrote, and `BRK.B`,
 * `MIPS.ST` and a bare ISIN all reach this page as the label somebody stored.
 */
const at = (ticker: string) => `/ticker/${encodeURIComponent(ticker)}`;

export const getBars = (ticker: string, range: string) =>
  get<Bars>(`${at(ticker)}/bars`, { range });

/**
 * The subject beside `others`, each rebased to the window's first day in
 * `base`. `others` left out draws the three indices; an empty list draws the
 * subject alone.
 */
export const getCompare = (
  ticker: string,
  range: string,
  base: string,
  others?: string[],
) => get<Comparison>(`${at(ticker)}/compare`, { range, base, with: others?.join(",") });

/** `base` buys the one converted figure: `price_base`, in the reader's money. */
export const getQuote = (ticker: string, base: string) =>
  get<Quote>(`${at(ticker)}/quote`, { base });

/** Once per symbol, not per range: it reads its own two years of daily bars. */
export const getTrend = (ticker: string) => get<Trend>(`${at(ticker)}/trend`);

export const getReaction = (ticker: string) =>
  get<EarningsReaction>(`${at(ticker)}/reaction`);
export const getMargins = (ticker: string) => get<Margins>(`${at(ticker)}/margins`);
export const getStockPay = (ticker: string) => get<StockPay>(`${at(ticker)}/stock-pay`);
export const getHealth = (ticker: string) =>
  get<FinancialHealth>(`${at(ticker)}/health`);
export const getDividend = (ticker: string) =>
  get<DividendRecord>(`${at(ticker)}/dividend`);
export const getBigHolders = (ticker: string) =>
  get<BigHolders>(`${at(ticker)}/big-holders`);
export const getTargetHistory = (ticker: string) =>
  get<TargetHistory>(`${at(ticker)}/target-history`);
export const getNewsFeed = (ticker: string) => get<NewsFeed>(`${at(ticker)}/news-feed`);
export const getLevels = (ticker: string) => get<Levels>(`${at(ticker)}/levels`);

export const getDownside = (ticker: string, base: string) =>
  get<Downside>(`${at(ticker)}/downside`, { base });
export const getAbout = (ticker: string) => get<About>(`${at(ticker)}/about`);
export const getInsiderAftermath = (ticker: string) =>
  get<InsiderAftermath>(`${at(ticker)}/insider-aftermath`);
export const getEvents = (ticker: string) => get<PriceEvents>(`${at(ticker)}/events`);

export const getProfile = (ticker: string) => get<Profile>(`${at(ticker)}/profile`);

/** `base` is the account's reporting currency: value and weight are quoted in it. */
export const getPosition = (ticker: string, base: string) =>
  get<TickerPosition>(`${at(ticker)}/position`, { base });

/** Rows the transactions card asks for: every one a holding plausibly has. */
const TX_LIMIT = 1000;

/**
 * The ledger rows of this one holding, newest first. `exact`: the rows its
 * position is replayed from, never another listing's of the same symbol.
 */
export const getTransactions = (ticker: string, base: string) =>
  get<Transactions>("/portfolio/transactions", {
    ticker,
    exact: "true",
    base,
    limit: TX_LIMIT,
  });

/**
 * The position as the page reads it: every list there, even when the answer
 * that landed lost one. The route always sends them, yet a position without
 * `trades` reached the split check on an iPhone (prod 2026-11-13) and
 * `trades.some` blanked the whole page; no path that drops them was found,
 * so the page reads one place that cannot.
 */
export function heldPosition(
  data: TickerPosition | null | undefined,
): TickerPosition | null {
  if (!data) return null;
  if (Array.isArray(data.trades) && Array.isArray(data.custody) && data.brokers)
    return data;
  return {
    ...data,
    trades: Array.isArray(data.trades) ? data.trades : [],
    custody: Array.isArray(data.custody) ? data.custody : [],
    brokers: data.brokers ?? {},
  };
}

/** Forward splits the book lacks for this name. Writes nothing. */
export const getSplits = (ticker: string) => get<TickerSplits>(`${at(ticker)}/splits`);

/** Write the named splits as one undoable edit; the server re-scans first. */
export const applySplits = (ticker: string, dates: string[]) =>
  send<TickerSplitsApplied>("POST", `${at(ticker)}/splits`, { dates });

/** Take back an edit by its journal id — what `applySplits` answered with. */
export const undoChange = (changeId: number) =>
  send<unknown>("DELETE", `/portfolio/changes/${changeId}`);

/** Every row of this holding as one deletion, planned: nothing is written. */
export const planRemoval = (ticker: string) =>
  send<EditPlan>("POST", `/portfolio/positions/${encodeURIComponent(ticker)}/removal`);

/** One ledger row, as `POST /portfolio/changes/plan` takes it in an `add` op. */
export type TradeRow = {
  date: string;
  ticker: string;
  action: "buy" | "sell";
  quantity: number;
  price: number;
  currency: string;
  fee: number;
  note: string;
};

/** A typed buy or sale, planned: nothing is written. */
export const planTrade = (row: TradeRow) =>
  send("POST", "/portfolio/changes/plan", { ops: [{ op: "add", row }] });

/**
 * Whether a typed price fits its day's close (`fits: false` for 70.004 on a
 * 75 stock). `fits: null` when the market could not say: never a refusal.
 */
export const checkPrice = (row: TradeRow) =>
  get<PriceCheck>(`${at(row.ticker)}/price-check`, {
    day: row.date,
    price: row.price,
    currency: row.currency,
  });

/** What `ticker` closed at on `day`, or the session before it; null when nobody could say. */
export const dayClose = (ticker: string, day: string, currency: string) =>
  get<PriceCheck>(`${at(ticker)}/price-check`, { day, currency }).then(
    (answer) => answer.close ?? null,
  );

/** Apply a plan the reader saw, under its token: journalled, one undo away. */
export const commitPlan = (plan: EditPlan, summary: string) =>
  send("POST", "/portfolio/changes", {
    ops: plan.ops,
    token: plan.token,
    summary,
  });

/** …and here it buys one tile: the market cap restated in the reader's money. */
export const getMetrics = (ticker: string, base: string) =>
  get<Metrics>(`${at(ticker)}/metrics`, { base });

export const getFinancials = (ticker: string) =>
  get<Financials>(`${at(ticker)}/financials`);

export const getValuation = (ticker: string) =>
  get<Valuation>(`${at(ticker)}/valuation`);

export const getDcf = (ticker: string) => get<Dcf>(`${at(ticker)}/dcf`);

export const getMoat = (ticker: string) => get<Moat>(`${at(ticker)}/moat`);

export const getShorts = (ticker: string) => get<Shorts>(`${at(ticker)}/shorts`);
export const getInsiders = (ticker: string) => get<Insiders>(`${at(ticker)}/insiders`);

/** Rating split, price targets and EPS revisions — all of it consensus. */
export const getAnalysts = (ticker: string) => get<Analysts>(`${at(ticker)}/analysts`);

/** Implied volatility and the put/call mix; `listed: false` for most non-US names. */
export const getOptions = (ticker: string) => get<OptionsView>(`${at(ticker)}/options`);

/** `base` is the reader's currency: the capture ratio is read in it. */
export const getFund = (ticker: string, base: string) =>
  get<Fund>(`${at(ticker)}/fund`, { base });

/** The reader's entry checklist on the name; `set: false` without one. */
export const getEntryFit = (ticker: string) => get<EntryFit>(`${at(ticker)}/entry`);

/** The fund against the reader's book: overlap, sectors, what their fills cost. */
export const getFundFit = (ticker: string, base: string) =>
  get<FundFit>(`${at(ticker)}/fund/fit`, { base });

export const getCrypto = (ticker: string) => get<AssetStats>(`${at(ticker)}/crypto`);

/** Sentiment, Mayer, 200-week, halving: the nightly scan plus the coin's closes. */
export const getCryptoCycle = (ticker: string) =>
  get<CryptoCycle>(`${at(ticker)}/crypto/cycle`);

/** null — not an error — when no venue lists the coin's perpetual. */
export const getCryptoPositioning = (ticker: string) =>
  get<CryptoPositioning | null>(`${at(ticker)}/crypto/positioning`);

/** The reader's coin against their crypto sleeve, in `base`. */
export const getCryptoHolding = (ticker: string, base: string) =>
  get<CryptoHolding>(`${at(ticker)}/crypto/holding`, { base });

export const getPeers = (ticker: string) =>
  get<{ ticker: string; related: Peer[] }>(`${at(ticker)}/peers`);

/**
 * The comps table in one request, never one per name: the medals rank the
 * tickers against each other, so they only mean anything computed in a single
 * pass.
 */
export const getComparables = (tickers: string[]) =>
  get<Comparables>("/comparables", { tickers: tickers.join(",") });

/** Sector per ticker (memo only, "" when unknown), in the route's 50-name chunks. */
export async function getSectors(tickers: string[]): Promise<Record<string, string>> {
  const out: Record<string, string> = {};
  for (let at = 0; at < tickers.length; at += 50) {
    const body = await get<{ profiles: { ticker: string; sector?: string | null }[] }>(
      "/market/profiles",
      { tickers: tickers.slice(at, at + 50).join(",") },
    );
    for (const row of body.profiles) out[row.ticker.toUpperCase()] = row.sector ?? "";
  }
  return out;
}

/** The last company the account opened, or null — newest first on the wire. */
export const getLastViewed = () =>
  get<{ tickers: string[] }>("/search/recent").then((body) => body.tickers[0] ?? null);

/**
 * The tracked symbols, with `entries` always a list. Prod 2026-11-21 (safari/ios,
 * /ticker): a body painted without it took the whole page down in the merge
 * with the rows just written, the same unexplained shape Home's market card
 * met. A missing list reads as an empty watchlist; the live answer replaces it.
 */
export const getWatchlist = () =>
  get("/watchlist").then((body) => ({ ...body, entries: body?.entries ?? [] }));

export const getTags = () => get<{ tags: string[] }>("/watchlist/tags");

export const searchTickers = (q: string, limit = 12) =>
  findTickers<SearchMatch>(q, { limit });

/**
 * An upsert: favouriting or tagging a symbol that is only held — or only
 * searched for — lists it. PATCH would 404 on exactly the
 * symbols somebody is most likely to be starring.
 */
export const follow = (ticker: string, fields: EntryFields) => {
  // A star or a group changes the ticker's own-list row in every search box.
  forgetSearches();
  return send("POST", "/watchlist", { ticker, ...fields });
};

export const getAlerts = (ticker: string) =>
  get<{ ticker: string; alerts: AlertRule[] }>(
    `/watchlist/${encodeURIComponent(ticker)}/alerts`,
  );

/**
 * The whole set, every time: the rules carry no ids, so "change the second
 * one" is not a request the server could honour.
 */
export const setAlerts = (ticker: string, alerts: AlertRule[]) =>
  send<{ ticker: string; alerts: AlertRule[] }>(
    "PUT",
    `/watchlist/${encodeURIComponent(ticker)}/alerts`,
    { alerts },
  );

export const getAlertTypes = () => get<{ forms: AlertForm[] }>("/alert-types");
