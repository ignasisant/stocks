/**
 * What `/api/v1/review` answers with. Mirrors `Review` / `ReviewRow` in
 * `src/stocks/schemas/`.
 *
 * Verdicts and reasons are keys: the words are the catalog's
 * (`review.verdict_<key>`, `review.reason_<code>`). Every figure that could not
 * be measured is `null` — a name with no fundamentals has no quality score,
 * which is not a score of zero.
 */

export type Verdict =
  | "sell"
  | "trim"
  | "hold"
  | "add"
  | "bet"
  | "core"
  | "cash"
  | "buy"
  | "watch"
  | "pass"
  | "unrated";

export type ReviewRow = {
  ticker: string;
  symbol: string;
  kind: string | null;
  /** Yahoo's sector name, English; null for a fund or a name never profiled. */
  sector: string | null;
  /** Yahoo's country name, English; null when never profiled. */
  country: string | null;
  /** Quote currency (pence folded to pounds); null when never profiled. */
  currency: string | null;
  held: boolean;
  verdict: Verdict;
  reasons: string[];
  quality: number | null;
  cheapness: number | null;
  metrics: Record<string, number | null>;
  value: number | null;
  /** One held share's last price in `currency`; null outside the book.
   * Optional for an older server. */
  price?: number | null;
  weight: number | null;
  risk_share: number | null;
  pnl: number | null;
  pnl_pct: number | null;
  target_weight: number | null;
  /** Base-currency money to buy (+) or sell (-) to reach the target. */
  delta: number | null;
  /** What an add would take beyond `delta` that the sales do not pay for. */
  new_money?: number | null;
  /** Extra tax this year if the sale is made, in `plan.tax_currency`. */
  tax: number | null;
  /** First day a buy no longer undoes a loss sold inside the window. */
  buy_after: string | null;
  /** On the watchlist (held or not), starred, and the groups it is filed in. */
  watched: boolean;
  favorite: boolean;
  lists: string[];
  /** The reader's entry checklist read on a buy or an add, empty otherwise;
   * a warning beside the verdict, never a change to it. Optional for an
   * older server. */
  entry?: EntryCheck[];
};

/** One checklist line on one company: `value` in the line's own unit (a
 * percent or a multiple), null when the feed lacks it. */
export type EntryCheck = {
  rule: string;
  level: number;
  value: number | null;
  state: "pass" | "fail" | "unknown";
  /** "ex_goodwill" when ROIC was read without goodwill, above the reported one. */
  basis?: string | null;
};

export type Review = {
  base: string;
  as_of: string;
  /** No import of its own (demo rows do not count): nothing was judged, and
   * the page draws `/review/preview` behind the import wall. */
  locked?: boolean;
  total: number | null;
  held: ReviewRow[];
  candidates: ReviewRow[];
  plan: {
    sells: number;
    buys: number;
    tax: number | null;
    tax_currency: string;
    /** The rows' `new_money` added up: adds that wait for new cash. */
    new_money?: number;
  };
  unpriced: number;
  /** Names whose figures missed the server's time budget; read unrated. */
  pending?: number;
  jurisdiction: string;
  /** "chosen" when the reader picked a residence; else how it was assumed. */
  tax_status: string;
  added: string[];
  /** The weights the verdicts were drawn at; some scale with the book. */
  lines?: ReviewLines | null;
  /** What the page says about the book as a whole (`review.note_<key>`). */
  notes: ReviewNote[];
  investor_plan?: ReviewInvestorPlan;
};

export type ReviewLines = {
  /** From here one company is a concentration; null with too few. */
  concentrated: number | null;
  small: number;
  add_to: number;
  sector: number;
};

export type ReviewNote = {
  key:
    | "few_names"
    | "sector_heavy"
    | "country_heavy"
    | "currency_heavy"
    | "fund_core"
    | "cash_heavy"
    | "crypto_heavy"
    | "tax_offset"
    | "plan_over"
    | "plan_under"
    | string;
  count: number | null;
  /** Yahoo's sector name, English. */
  sector: string | null;
  /** Yahoo's country name, English. */
  country: string | null;
  currency: string | null;
  weight: number | null;
  /** Money in `plan.tax_currency` (the saving, for `tax_offset`). */
  amount: number | null;
  tickers: string[];
  /** ISO day a repurchase stops undoing the loss. */
  day: string | null;
  /** The same for crypto, under a likely rule. Optional for an older server. */
  crypto_day?: string | null;
  /** The plan's bucket (`plan_over`/`plan_under`): stocks, cash… */
  bucket?: string | null;
  /** That bucket's target, a fraction like `weight`. */
  target?: number | null;
};

/** How the investor plan shaped the page (`GET /review` `investor_plan`). */
export type ReviewInvestorPlan = {
  /** The account saved a plan; false keeps every line the page's own. */
  set: boolean;
  /** One of the plan's caps replaced a line the page would have drawn. */
  limits_used: boolean;
  drift: { bucket: string; weight: number; target: number; side: "over" | "under" }[];
  /** ISO day of the next scheduled contribution. */
  next_contribution: string | null;
  /** Its amount in the page's base currency. */
  contribution: number | null;
};

/** Where a name sat on the review's map the day a window opened. */
export type ScorePoint = {
  quality: number;
  cheapness: number;
  /** "record": the scores the review gave it that day; "filings": none was
   * kept, so the business as its filings stood then, at that day's share
   * price; "price": no filing that old, so today's business at that price. */
  source: "record" | "filings" | "price";
};

/** One name's total return per window, in the page's currency, a fraction. */
export type NameReturns = {
  ticker: string;
  returns: Partial<Record<"1m" | "6m" | "1y" | "2y", number | null>>;
  /** The ETF its sector is measured by; null for a fund or a coin. */
  sector_etf: string | null;
  /** Per window, where it sat on the map, plus "18m": the trail's half-year
   * step that is no column. A window it cannot be placed in is missing.
   * Older servers leave it out. */
  then?: Partial<Record<"1m" | "6m" | "1y" | "18m" | "2y", ScorePoint>>;
};

/** What `/api/v1/review/returns` answers with (`ReviewReturns`). */
export type ReviewReturns = {
  base: string;
  as_of: string;
  names: NameReturns[];
  /** SPY first, then each sector ETF a name points at. */
  benchmarks: NameReturns[];
  missing: string[];
  /** Names still downloading on the server; asking again finds them. */
  pending: number;
};
