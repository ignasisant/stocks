/**
 * The shapes `/api/v1/ticker/*` and the handful of routes beside it actually
 * send, transcribed from `src/stocks/schemas/`.
 *
 * Every `| null` here is one the API means. A position nobody could price has
 * no value, an indicator still warming up has no reading, a company no
 * regulator publishes insider filings for has no source — and none of those is
 * a zero. They are typed nullable so no renderer can quietly print one as a
 * figure.
 */

import type { EntryCheck, Verdict } from "../review/types";

export type { WatchlistEntry } from "../../api.gen";

export type Bars = {
  ticker: string;
  range: string;
  /** Bar size the range downloads at, e.g. `1d`. Decides what a gap means. */
  interval: string;
  /** Exchange-local wall time, no zone — the axis the page draws. */
  dates: string[];
  /** Column per series, aligned to `dates`. Null is absent, not zero. */
  series: Record<string, (number | null)[]>;
  dividends: (number | null)[];
  /**
   * Plotly-shaped axis breaks hiding closed-market time. This page plots on a
   * bar INDEX rather than a timestamp, which removes the same gaps without
   * them, so the field is carried and unused rather than silently dropped.
   */
  rangebreaks: Record<string, unknown>[];
  /** The listing's first trading day (`YYYY-MM-DD`); null when unknown. */
  listed?: string | null;
  /**
   * The range labels worth offering, in display order: a window longer than
   * the listing's whole history is left out, since it draws what "max" does.
   */
  ranges?: string[];
};

/**
 * `/trend`: where the price sits against its 200-session average, its 12-1
 * momentum and its return against the listing's home index. Every figure is a
 * fraction and null until the history reaches it — a listing younger than a
 * year has no 12-1, and a coin or an index has no home index to beat.
 */
export type Trend = {
  ticker: string;
  /** up: above a rising 200-day average; down: below a falling one. */
  state: "up" | "down" | "mixed" | null;
  price: number | null;
  sma50: number | null;
  sma200: number | null;
  sma200_rising: boolean | null;
  pct_vs_sma200: number | null;
  mom_12_1: number | null;
  pct_from_high: number | null;
  high_52w: number | null;
  low_52w: number | null;
  rs_6m: number | null;
  rs_12m: number | null;
  bench: string | null;
  bench_name: string | null;
  rsi14: number | null;
  atr_pct: number | null;
  /** Daily bars the read stood on; 0 when there was no history at all. */
  sessions: number;
};

export type Quote = {
  ticker: string;
  price: number | null;
  /** Day move, as a fraction. */
  pct: number | null;
  /** "pre", "post", or null for the regular session. */
  session: string | null;
  as_of: string | null;
  /** Date of the close `pct` starts from; null for a coin or an undated row. */
  ref_close?: string | null;
  /** True when a reader should be told it: a weekend, a holiday, a gap. */
  ref_close_note?: boolean;
  /** Inside the regular session the bars already track the live price. */
  market_open: boolean | null;
  /** The listing's own quote currency, minor units included (GBp). */
  currency: string | null;
  /** `price` restated in `base`, when the two differ and a rate was had. */
  price_base: number | null;
  fx_rate: number | null;
  fx_as_of: string | null;
  /** The reporting currency asked for. */
  base: string | null;
  /** The year's high and low in the listing's currency; null when the feed had no year. */
  high_52w?: number | null;
  low_52w?: number | null;
};

export type Trade = {
  date: string;
  /** buy | sell. */
  action: string;
  /** Already split-adjusted, so a pre-split buy plots where it belongs. */
  price: number;
  quantity: number;
  /** A staking or learn reward, not a purchase. */
  reward?: boolean;
};

export type Custodian = {
  /** Ledger note prefix. `manual` and `unknown` are buckets, not brands. */
  broker: string;
  /** Empty for those two buckets, whose names are translated, not branded. */
  name: string;
  logo: string | null;
  shares: number;
  /** Its fraction of the open position, 0..1. */
  share: number;
};

export type TickerPosition = {
  ticker: string;
  held: boolean;
  shares: number | null;
  currency: string | null;
  cost_native: number | null;
  avg_cost_native: number | null;
  base: string | null;
  /** Null means the price pass had nothing — never that it is worth zero. */
  value: number | null;
  weight: number | null;
  /** Basis in `base` at each trade date's rate: `value` minus this is the book's gain. */
  cost_base?: number | null;
  /** Every buy and sell, oldest first; present even when the position closed. */
  trades: Trade[];
  brokers: Record<string, number>;
  custody: Custodian[];
};

/** A forward split this name's ledger lacks, with the price that gave it away. */
export type TickerSplit = {
  date: string;
  /** Shares out per share in — 20 for a 20-for-1. */
  ratio: number;
  held_before: number;
  held_after: number;
  /** The pre-split buy price, as the statement printed it, and its day. */
  priced_at: number;
  priced_on: string;
  /** Yahoo's split-adjusted close that day. */
  market_close: number;
  currency: string;
  /** Written once and undone by the reader: never written again unasked. */
  declined: boolean;
};

export type TickerSplits = {
  ticker: string;
  splits: TickerSplit[];
  /** Yahoo was refusing us: an empty list means "could not tell". */
  throttled: boolean;
};

export type TickerSplitsApplied = {
  ticker: string;
  /** The journal entry; deleting `/portfolio/changes/{id}` undoes it. */
  change_id: number;
  splits: TickerSplit[];
};

export type Profile = {
  /** As stored: the label the ledger and every link keep. */
  ticker: string;
  /** What it resolves to. An ISIN-keyed holding reads as its ticker. */
  symbol: string;
  /** "" when no source knows one — print the symbol, never invent. */
  name: string;
  logo: string | null;
  is_crypto: boolean;
  is_fund: boolean;
  /**
   * What kind of thing this is — `stocks.data.asset_kind` — and so which
   * layout the page draws. null for a future or a currency pair, and absent
   * from an older server: both read as the booleans above.
   */
  asset?: string | null;
  /**
   * false when no such symbol exists — Yahoo has neither a quote nor a
   * history for it and nothing in the account knows it. Absent from an older
   * server, and true whenever the feed could not tell: both read as found.
   */
  found?: boolean;
};

export type AssetStats = {
  ticker: string;
  quote: string;
  market_cap: number | null;
  volume_24h: number | null;
  circulating_supply: number | null;
  high_52w: number | null;
  low_52w: number | null;
  /** All-time high in the pair's quote; the 52-week high when the scan has none. */
  ath?: number | null;
  ath_date?: string | null;
  /** "scan" (CoinGecko's peak) or "52w" (only the past year's). */
  ath_source?: "scan" | "52w" | null;
  fdv?: number | null;
  fdv_ratio?: number | null;
  /** none | some | heavy — the fdv_ratio's band. */
  dilution?: string | null;
  max_supply?: number | null;
  total_supply?: number | null;
  /** Circulating over the hard cap, 0..1; null for an uncapped coin. */
  issued_pct?: number | null;
  rank?: number | null;
  /** A key of `ticker.crypto_cat_*`, or null — never a guess. */
  category?: string | null;
};

/** A figure, its band key (an i18n suffix) and its tone. */
export type Banded = { value: number | null; band: string | null; tone: string | null };

type HalvingPhase = {
  last: string;
  days_since: number;
  next_est: string;
  days_to_next: number;
  progress: number;
};

type StablecoinSupply = {
  usd: number;
  change_30d: number | null;
  change_90d: number | null;
};

type CryptoOnchain = {
  kind: "chain" | "protocol" | string;
  name: string;
  tvl: number;
  tvl_change_30d: number | null;
  fees_30d: number | null;
  revenue_30d: number | null;
};

type ImpliedVol = {
  /** The index read: BTC or ETH. */
  coin: string;
  /** Annualised percent points (52 = 52%). */
  value: number;
  percentile: Banded | null;
  low: number | null;
  high: number | null;
  week_ago: number | null;
};

export type CryptoCycle = {
  ticker: string;
  quote: string;
  fear_greed: Banded | null;
  fear_greed_week: number | null;
  /** The past 90 days, oldest first, as [day, 0..100]. */
  fear_greed_history: [string, number][];
  btc_dominance: number | null;
  total_mcap: number | null;
  vol30: number | null;
  mayer: Banded | null;
  ratio_200w: Banded | null;
  vs_btc_90d: number | null;
  vs_nasdaq_90d: number | null;
  halving: HalvingPhase | null;
  stablecoins: StablecoinSupply | null;
  onchain: CryptoOnchain | null;
  scan_date: string | null;
};

export type CryptoPositioning = {
  ticker: string;
  venue: string;
  symbol: string;
  funding_8h: Banded | null;
  funding_7d_8h: Banded | null;
  annualized: number | null;
  oi_usd: number | null;
  oi_change_7d: number | null;
  implied_vol: ImpliedVol | null;
  as_of: string;
};

type CoinHarvest = {
  loss: number;
  saving: number | null;
  currency: string;
  blocked: boolean;
  window: string | null;
  clear_on: string | null;
  /** A coin that moves like it and defers nothing. Absent on an older server. */
  swap?: { ticker: string; correlation: number } | null;
};

export type CryptoHolding = {
  ticker: string;
  held: boolean;
  crypto_weight: number | null;
  crypto_share: number | null;
  sizing: "under" | "within" | "over" | null;
  custody: string[];
  harvest: CoinHarvest | null;
};

export type KpiSourceRow = {
  key: string;
  label: string;
  /** pct | x | money | score | ratio — how the raw number reads. */
  unit: string;
  /** fact | consensus | derived. */
  level: string;
  loader: string;
  verify: string;
  note: string;
  desc: string;
};

export type EarningsEvent = {
  date: string;
  eps_estimate: number | null;
  /** Null for a date that has not reported yet. */
  reported_eps: number | null;
  surprise_pct: number | null;
  beat: boolean | null;
};

/** A dated moment in a coin's history: halving, ETF approval, the Merge. */
export type CycleEvent = { date: string; kind: string };

export type PriceEvents = {
  ticker: string;
  earnings: EarningsEvent[];
  /** A coin's cycle events; absent from an older server. */
  cycle?: CycleEvent[];
};

export type Kpi = {
  key: string;
  label: string;
  value: number | string | null;
  /** Ready to print, units baked in; "n/a" when absent. */
  formatted: string;
  unit: string;
  /** fact | consensus | derived — print it, it is not decoration. */
  level: string;
  verdict: string | null;
  /** green | orange | red | gray. Colour by this, never by the label. */
  verdict_tone: string | null;
  desc: string;
  /** The rivals' [P25, median, P75], raw like `value`; null without three. */
  peer_band: [number, number, number] | null;
};

type MetricTile = {
  key: string;
  /** An i18n KEY, not a string: the API has no language. */
  label_key: string;
  help_key: string | null;
};

/** `review.judge_candidate` on this company, as the Review page's outside rows. */
export type TickerJudged = {
  verdict: Verdict;
  /** Codes; print `review.reason_<code>`. */
  reasons: string[];
  quality: number | null;
  cheapness: number | null;
  /** The cash flow's yearly growth, for ever, the price pays for; null off the standard lens. */
  implied_growth?: number | null;
  /** The lower of the cash flow's and the sales' multi-year pace. */
  past_growth?: number | null;
};

export type Metrics = {
  ticker: string;
  currency: string | null;
  quote_type: string | null;
  /** All 23 of them — a reference table, not a screen. */
  kpis: Kpi[];
  /** The handful the page actually draws, in order — per `lens`. */
  grid: MetricTile[];
  /** standard | financial | real_estate | utility. */
  lens: string;
  /** Whose middle `Kpi.peer_band` is: the nightly scan's cohort. */
  peers: { kind: "industry" | "sector"; name: string; count: number } | null;
  /** Trailing P/E on a normal year's margin, when this one is a peak. */
  normal_pe: number | null;
  /** Reported trailing P/E when `pe_ttm` drops one-offs; older servers omit it. */
  reported_pe?: number | null;
  /** The review's warning codes; print `review.reason_<code>`. */
  cautions: string[];
  /** The Review page's read as a new buy; null for a fund, absent on older servers. */
  judged?: TickerJudged | null;
  /** Market cap in the reader's own money; only computed with `?base=`. */
  market_cap_base: number | null;
  /** …formatted by the server, so the client never rounds it. */
  market_cap_base_formatted: string | null;
  fx_rate: number | null;
  fx_as_of: string | null;
  base: string | null;
};

type AnnualRow = {
  year: string;
  revenue: number | null;
  net_income: number | null;
  eps: number | null;
};

type ProjectedRow = {
  period: string;
  revenue: number | null;
  revenue_low: number | null;
  revenue_high: number | null;
  eps: number | null;
  eps_low: number | null;
  eps_high: number | null;
  /**
   * Carried forward on a growth rate past the last published estimate — a
   * guess, not a poll. The low/high range is null once this is true.
   */
  revenue_extrapolated: boolean;
  eps_extrapolated: boolean;
};

type QuarterlyEps = { period: string; eps: number | null };

export type Financials = {
  ticker: string;
  currency: string | null;
  annual: AnnualRow[];
  quarterly_eps: QuarterlyEps[];
  /** Consensus, not fact. Drawn apart from the reported years, never merged. */
  projection: ProjectedRow[];
  estimate_currency: string | null;
  /** "ESEF" when the annual rows are the issuer's filed report, not Yahoo's. */
  source?: string | null;
  source_years?: string[];
};

type ValuationWindow = {
  window: string;
  /** Its span in calendar days — what trims the series to what is shown. */
  days: number;
  mean: number | null;
  /** The mean of the recurring-EPS line over the same window; null with no line. */
  recurring_mean: number | null;
  median: number | null;
  low: number | null;
  high: number | null;
  percentile: number | null;
  premium: number | null;
};

export type Valuation = {
  ticker: string;
  /** Which filing feed backed it; null when none yields a series. */
  source: string | null;
  /** "ttm" (quarters) or "annual" (20-F filers: last fiscal year's EPS). */
  basis: string | null;
  /** Null when the line stops before the last close (newest year not filed). */
  current: number | null;
  /** Today's P/E on the grid's pe_ttm bands, and that band's tone. */
  current_verdict: string | null;
  current_tone: string | null;
  dates: string[];
  pe: (number | null)[];
  windows: ValuationWindow[];
  /** Today's P/E on recurring EPS (GAAP without one-off gains), approximate. */
  recurring_current: number | null;
  /** The recurring P/E on `dates`; empty when no line can be drawn. */
  recurring_pe: (number | null)[];
};

export type MoatPillar = {
  key: string;
  /** English; the fallback when the catalog lacks `label_key`. */
  label: string;
  label_key: string;
  score: number | null;
  /** The moat band's colour at this score (green | orange | red). */
  tone: string | null;
  weight: number;
  /** English; the fallback when the catalog lacks `detail_key`. */
  detail: string;
  detail_key: string;
  /** Fills `detail_key`: fractions as fractions, counts as counts. */
  facts: Record<string, number>;
};

/** The five-year DCF (`/ticker/{symbol}/dcf`): inputs, value and sensitivity. */
export type Dcf = {
  ticker: string;
  /** negative_fcf | lens | not_equity | no_data; null when valued. */
  reason: string | null;
  currency: string | null;
  price: number | null;
  fcf: number | null;
  net_debt: number | null;
  shares: number | null;
  growth: number | null;
  growth_source: string | null;
  wacc: number;
  terminal: number;
  value: number | null;
  upside: number | null;
  waccs: number[];
  terminals: number[];
  grid: (number | null)[][];
};

export type Moat = {
  ticker: string;
  score: number | null;
  rating: string | null;
  rating_key: string | null;
  /** The band's tone (green | orange | red); null with no score. */
  rating_tone: string | null;
  years: number;
  pillars: MoatPillar[];
};

type InsiderTrade = {
  date: string | null;
  insider: string;
  role: string;
  code: string;
  /** The code in English words — the fallback when the catalog lacks it. */
  label: string;
  /** Signed: negative for a disposal. */
  shares: number;
  price: number | null;
  /** Signed notional; null with no price. Never summed across currencies. */
  value: number | null;
  /** A real purchase or sale (P/S), not a grant or an option exercise. */
  is_open_market: boolean;
  currency: string | null;
  /** When the market could first see it (filing date). */
  filed?: string | null;
  /**
   * Open-market buys only: "routine" when the same insider bought in that
   * calendar month in each of the three years before, "not_routine"
   * otherwise; null when the feed does not reach that far back.
   */
  pattern?: "routine" | "not_routine" | string | null;
  /** Open-market buys only: percent more shares than they held before. */
  stake_pct?: number | null;
  /**
   * Open-market SEC lines only: "plan" (a 10b5-1 plan set up beforehand),
   * "cover" (sold to pay the tax on vesting shares), "own" (a decision of
   * the day); null when the filing has not been read yet, or not SEC.
   */
  basis?: "plan" | "cover" | "own" | string | null;
};

export type InsiderSummary = {
  window_days: number;
  buy_count: number;
  sell_count: number;
  buy_shares: number;
  sell_shares: number;
  buy_value: number;
  sell_value: number;
  buyers: number;
  sellers: number;
  net_value: number;
  /** Two or more distinct insiders buying, outweighing the sells. */
  cluster_buy: boolean;
  /** Buyers with at least one purchase off their own calendar. */
  deliberate_buyers?: number;
  /** Buyers whose every purchase was routine. */
  routine_buyers?: number;
  /** Sells on a 10b5-1 plan or to cover tax: kept out of the sell side. */
  planned_sell_count?: number;
  planned_sell_value?: number;
  /** Sells still counted as own because their filing is not read yet. */
  unread_sell_count?: number;
};

type ShortHolderRow = { name: string; pct: number; date: string | null };

/** US short interest and FINRA short volume. Every figure may be null. */
type UsShortInterest = {
  /** Percent of the float, 6.4 not 0.064. */
  pct_float: number | null;
  shares_short: number | null;
  days_to_cover: number | null;
  /** Shares short against the prior reporting period, percent. */
  change_pct: number | null;
  as_of: string | null;
  /** Percent of recent volume that was a short sale: volume, not a position. */
  volume_ratio: number | null;
  volume_days: number | null;
  volume_as_of: string | null;
};

/** EU net shorts of 0.5% or more, as the national authority published them. */
type EuShortPositions = {
  source: "AFM" | "BaFin" | "FCA" | string;
  issuer: string;
  total_pct: number;
  as_of: string | null;
  /** Largest first; empty for the FCA, which publishes only the aggregate. */
  holders: ShortHolderRow[];
  holders_count: number;
};

export type Shorts = {
  ticker: string;
  us: UsShortInterest | null;
  /** null: not covered or not loaded yet, never "nobody is short". */
  eu: EuShortPositions | null;
};

export type Insiders = {
  ticker: string;
  /** null means nobody publishes for this name — not that nothing happened. */
  source: string | null;
  summary: InsiderSummary | null;
  trades: InsiderTrade[];
  /**
   * Whether the SEC map knows the symbol; null when the lookup failed. It is
   * what tells "a US filer whose insiders have not traded" from "a foreign
   * issuer that never files Form 4".
   */
  sec_filer: boolean | null;
  /**
   * With no trades: true when the issuer files as a foreign private issuer
   * (20-F, 40-F, 6-K), whose insiders report at home, not to the SEC.
   */
  foreign_issuer?: boolean | null;
};

/** One month of the sell-side split. */
export type AnalystMonth = {
  /** "YYYY-MM". */
  month: string;
  strong_buy: number;
  buy: number;
  hold: number;
  sell: number;
  strong_sell: number;
  total: number;
  /** 1 (strong buy) .. 5 (strong sell). */
  mean: number | null;
};

/** 12-month price targets, in the quote's currency. Consensus, never fact. */
type AnalystTargets = {
  low: number | null;
  median: number | null;
  mean: number | null;
  high: number | null;
  /** Fractions: 0.12 is a target 12% above the price. */
  upside_mean: number | null;
  upside_median: number | null;
  /** (high - low) / mean. */
  dispersion: number | null;
};

export type EpsRevisionRow = {
  /** "0y" current FY, "+1y" next FY. */
  period: string;
  current: number | null;
  /** Fractions over the old figure's magnitude. */
  change_7d: number | null;
  change_30d: number | null;
  change_90d: number | null;
  up_7d: number | null;
  up_30d: number | null;
  down_7d: number | null;
  down_30d: number | null;
};

export type RatingChange = {
  /** ISO day. */
  date: string;
  firm: string;
  action: "upgrade" | "downgrade" | "initiated" | "reiterated";
  from_grade: string | null;
  to_grade: string | null;
  target: number | null;
  prior_target: number | null;
  target_move: "raised" | "lowered" | "set" | null;
};

/** What the listed options say. `listed` false: nothing is traded on the name. */
export type OptionsView = {
  ticker: string;
  listed: boolean;
  /** Annualised at-the-money implied volatility; 0.32 is 32 %. */
  iv: number | null;
  iv_expiry: string | null;
  iv_days: number | null;
  put_call_oi: number | null;
  put_call_volume: number | null;
  open_interest: number;
  expiries: number;
};

export type Analysts = {
  ticker: string;
  currency: string | null;
  price: number | null;
  /** Ratings in the latest month; 0 when nobody covers the name. */
  analysts: number;
  /** False under `min_coverage`: one or two opinions are not a consensus. */
  covered: boolean;
  min_coverage: number;
  rating: string | null;
  rating_mean: number | null;
  /** Oldest month first. */
  months: AnalystMonth[];
  targets: AnalystTargets | null;
  revisions: EpsRevisionRow[];
  /** Newest first; empty when Yahoo lists none (most non-US names). */
  changes: RatingChange[];
};

type FundHolding = { symbol: string; name: string; weight: number };

export type Fund = {
  ticker: string;
  is_fund: boolean;
  name: string;
  quote_type: string | null;
  currency: string | null;
  category: string | null;
  family: string | null;
  expense_ratio: number | null;
  aum: number | null;
  dividend_yield: number | null;
  turnover: number | null;
  description: string;
  legal_type: string | null;
  bond_duration: number | null;
  /** Over half in bonds: duration replaces the top-ten tile. */
  is_bond_fund: boolean;
  holdings: FundHolding[];
  /** What those holdings add up to — a floor on concentration, not the book. */
  disclosed_weight: number;
  /** [[label, fraction], …] */
  sectors: [string, number][];
  asset_classes: [string, number][];
  /** Set for a listed closed-end fund, which Yahoo files as an ordinary share. */
  closed_end?: ClosedEnd | null;
  /** Set for a money-market fund: what it yields, against the rate it tracks. */
  cash?: CashYield | null;
  /** Average value traded a day on this listing, in `traded_currency`. */
  average_traded?: number | null;
  traded_currency?: string | null;
  wrapper?: FundWrapper | null;
  /** Upside and downside capture against the index the basket reads against. */
  capture?: FundCapture | null;
  /** The same over the last 36 common months: a window beside the full one. */
  capture_3y?: FundCapture | null;
};

/**
 * How much of the index's rise a fund kept in its up months, and of its fall
 * in its down months, over the months both have. Fractions: 1.05 is 105 %.
 */
type FundCapture = {
  up: number;
  down: number;
  months: number;
  /** ISO month-end: the first month the ratio counts. */
  since: string;
  /** The index, by name. */
  benchmark: string;
  /** The reader's currency both series were put in. */
  currency: string;
};

/**
 * What the fund's name and ISIN say about its wrapper. A field the name is
 * silent on is null: replication is only ever "synthetic" when the name says
 * so, never "physical".
 */
export type FundWrapper = {
  /** acc | dist */
  share_class: string | null;
  /** ISO country: IE, LU, DE, FR, US… */
  domicile: string | null;
  ucits: boolean;
  /** The currency the share class is hedged to. */
  hedged: string | null;
  synthetic: boolean;
  tracks: string | null;
  /** em | china | japan | nasdaq | world | europe | us */
  exposure: string | null;
  /** Today's stretch when the line and its stocks trade at once, UTC ISO. */
  window_start: string | null;
  window_end: string | null;
  /** The stocks' market is shut through the whole of the line's session. */
  underlying_closed: boolean;
};

type FundOverlap = {
  symbol: string;
  name: string;
  fund_weight: number;
  book_weight: number;
};

type FundSectorRow = {
  label: string;
  book: number;
  fund: number;
  /** The book's share with the fund taken out; null when it is not held. */
  without: number | null;
};

/** The reader's entry checklist read on this company (`GET …/entry`). */
export type EntryFit = {
  ticker: string;
  /** Whether the reader keeps a checklist at all. */
  set: boolean;
  met: number;
  failed: number;
  unknown: number;
  total: number;
  lines: EntryCheck[];
};

/** A fund against the reader's book. Fractions throughout. */
export type FundFit = {
  ticker: string;
  base: string | null;
  held: boolean;
  fund_share: number | null;
  /** The fund's disclosed top holdings the book also holds directly. */
  overlap: FundOverlap[];
  overlap_weight: number;
  disclosed_weight: number;
  sectors: FundSectorRow[];
  /** The plan's cap on one sector. */
  sector_cap: number | null;
  /** Buys and sells of the fund in the ledger. */
  trades: number;
  /** Measured half-spread paid per unit traded. */
  spread: number | null;
  commission: number | null;
  /** Tax residence: ES, PT, US… */
  jurisdiction: string | null;
};

/**
 * A money-market fund's yield and the central-bank rate beside it.
 *
 * Off its own adjusted closes (`source: "price"`) for an accumulating fund;
 * off a year of payouts (`"distribution"`) for one whose NAV is pinned at 1,
 * which has no three-month figure. Fractions throughout.
 */
type CashYield = {
  yield_3m: number | null;
  yield_1y: number | null;
  as_of: string | null;
  source: "price" | "distribution";
  /** ecb | fed — null when the fund's currency has no bank mapped. */
  bank: string | null;
  policy_rate: number | null;
  policy_as_of: string | null;
};

/** Where a closed-end fund figure was read: yahoo | yahoo_nav | edgar_xbrl | edgar_nport. */
export type FigureSource = string;

export type SourcedFigure = {
  value: number | null;
  /** null when no source had the figure. */
  source: FigureSource | null;
  as_of: string | null;
  /** Sources asked that had nothing — why a tile is empty, or unchecked. */
  tried: FigureSource[];
};

/** A figure filed with the SEC against Yahoo's for the same session. */
export type SourceCheck = {
  metric: "nav" | "premium" | string;
  as_of: string;
  official: number;
  official_source: FigureSource;
  /** null when Yahoo has no row for that session. */
  market: number | null;
  market_source: FigureSource;
  /** null when nothing was compared — not the same as agreeing. */
  agree: boolean | null;
  tolerance: number;
};

export type ClosedEnd = {
  nav_symbol: string;
  nav: SourcedFigure;
  price: SourcedFigure;
  /** Price ÷ NAV − 1: −0.05 is a 5% discount. */
  premium: SourcedFigure;
  distribution_rate: SourcedFigure;
  expense_ratio: SourcedFigure;
  net_assets: SourcedFigure;
  total_assets: SourcedFigure;
  leverage: SourcedFigure;
  holdings_count: number | null;
  holdings_as_of: string | null;
  checks: SourceCheck[];
};

export type Comparables = {
  tickers: string[];
  labels: string[];
  /** The KPI keys behind `labels`; absent from an older server. */
  keys?: string[];
  /** Per row, whether a lower figure is the better one; absent from an older server. */
  lower_better?: boolean[];
  rows: Record<string, string[]>;
  medals: Record<string, string>;
  /** The rivals' median per row (all but the first ticker); "" for none. */
  peer_median: string[];
  /** The rivals' P25 – P75 per row; "" for none. */
  peer_range: string[];
  /** Ticker to the rows where it sits over 3σ from the others' median. */
  outliers: Record<string, number[]>;
};

/** rival: same-industry cohort; watched: same-industry names Yahoo readers co-view. */
export type Peer = { ticker: string; name: string; source: "rival" | "watched" };

export type SearchMatch = {
  ticker: string;
  name: string;
  /** watch | crypto | fund | sec | world | analyze — the tier that answered. */
  kind: string;
  /** favorite | held | "" — own-list rows only. */
  mark: string;
  /** Venue, worldwide rows only: what tells MIPS.ST apart from MIPS. */
  exchange: string;
  /** An asset kind, "fund" for one not yet narrowed, or null to draw no pill. */
  asset?: string | null;
};

/**
 * One rule on a watchlist entry. Which fields it uses depends on its type —
 * see `AlertForm`, which is the table that says so.
 */
export type AlertRule = {
  type: string;
  price?: number | null;
  pct?: number | null;
  level?: number | null;
  window?: number | null;
};

/**
 * How one alert type is entered: which number it asks for, and what to
 * prefill. Served rather than hardcoded so a new type reaches this page.
 */
export type AlertForm = {
  type: string;
  field: "price" | "pct" | "level" | null;
  default: number | null;
  window: number | null;
};

/** The fields a watchlist write may carry. Only the ones sent are applied. */
export type EntryFields = { favorite?: boolean; tags?: string[]; name?: string };

/** One line on the comparison card: cumulative return per date, in `base`. */
export type CompareLine = {
  ticker: string;
  name: string;
  role: "subject" | "index" | "sector" | "peer" | "pick";
  points: (number | null)[];
};

/** A name the card offers to draw: the indices, the sector's ETF, peers. */
export type CompareOffer = {
  ticker: string;
  name: string;
  role: "index" | "sector" | "peer";
  /** The subject's sector, on the sector ETF's offer. */
  sector: string | null;
};

/** `GET /ticker/{symbol}/compare`. */
export type Comparison = {
  ticker: string;
  range: string;
  base: string;
  dates: string[];
  /** Inception only: the book's first buy; `dates` opens on or after it. */
  since?: string | null;
  /** Inception only: no session before `since`, so the lines open on the listing. */
  listed_later?: boolean;
  lines: CompareLine[];
  offered: CompareOffer[];
  /** Asked for but not drawn: no history, or no rate into `base`. */
  missing: string[];
};

/** One reported quarter and what the price did across it. */
export type ReactionRow = {
  date: string;
  surprise_pct: number | null;
  beat: boolean | null;
  /** Last close before the date against the first after, in %. */
  move_pct: number | null;
  /** The same base against the third session after; null while open. */
  kept_pct: number | null;
};

export type EarningsReaction = {
  ticker: string;
  /** Newest first. */
  rows: ReactionRow[];
};

type MarginRow = {
  year: string;
  gross: number | null;
  operating: number | null;
  net: number | null;
  fcf: number | null;
};
/** Oldest first. */
export type Margins = { ticker: string; rows: MarginRow[] };

type PayRow = {
  year: string;
  sbc: number | null;
  fcf: number | null;
  real_fcf: number | null;
  sbc_pct_revenue: number | null;
  sbc_pct_fcf: number | null;
  shares_change_pct: number | null;
};
/** Oldest first; `currency` is the statements' own. */
export type StockPay = { ticker: string; currency: string | null; rows: PayRow[] };

type HealthSignal = {
  key: string;
  group: "profit" | "balance" | "efficiency";
  passed: boolean | null;
};
export type FinancialHealth = {
  ticker: string;
  year: string | null;
  score: number | null;
  judged: number;
  signals: HealthSignal[];
};

type DividendRow = {
  year: number;
  paid: number;
  count: number;
  change_pct: number | null;
};
export type DividendRecord = {
  ticker: string;
  currency: string | null;
  ttm: number | null;
  ttm_count: number;
  yield_pct: number | null;
  payout_pct: number | null;
  last_ex: string | null;
  last_amount: number | null;
  streak: number;
  cagr_pct: number | null;
  /** Complete years, newest first. */
  rows: DividendRow[];
};

export type Holder13F = {
  name: string;
  pct_held: number | null;
  change_pct: number | null;
  shares: number | null;
  value: number | null;
  status: "new" | "added" | "cut" | "held" | "sold_out" | null;
};
export type BigHolders = {
  ticker: string;
  as_of: string | null;
  institutions_pct: number | null;
  insiders_pct: number | null;
  holders: Holder13F[];
  sold_out: Holder13F[];
};

export type About = {
  ticker: string;
  summary: string | null;
  sector: string | null;
  industry: string | null;
  country: string | null;
  city: string | null;
  website: string | null;
  employees: number | null;
  ceo: string | null;
  ceo_title: string | null;
  currency: string | null;
  revenue_per_employee: number | null;
};
export type InsiderAfterRow = {
  date: string;
  insider: string;
  role: string;
  side: "buy" | "sell";
  value: number | null;
  move_pct: number;
  early_pct: number | null;
  right: boolean | null;
};
export type InsiderAftermath = {
  ticker: string;
  currency: string | null;
  buys: number;
  buys_right: number;
  sells: number;
  sells_right: number;
  rows: InsiderAfterRow[];
};

export type DownsideStep = {
  kind: "fall" | "low" | "rule";
  price: number;
  drop_pct: number;
  loss: number | null;
  rule: string | null;
  level: number | null;
};
export type Downside = {
  ticker: string;
  held: boolean;
  base: string | null;
  currency: string | null;
  shares: number | null;
  price: number | null;
  value: number | null;
  high: number | null;
  from_high_pct: number | null;
  var_pct: number | null;
  cvar_pct: number | null;
  var_loss: number | null;
  cvar_loss: number | null;
  from_high_loss: number | null;
  steps: DownsideStep[];
};

export type PriceLevel = {
  kind: "high_52w" | "low_52w" | "swing_low" | "sma20" | "sma50" | "sma200";
  price: number;
  dist_pct: number;
  day: string | null;
};
export type TrendCheck = {
  kind: "above_sma20" | "above_sma50" | "above_sma200" | "golden" | "momentum";
  ok: boolean;
  a: number;
  b: number | null;
};
export type Levels = {
  ticker: string;
  price: number | null;
  levels: PriceLevel[];
  checks: TrendCheck[];
  rsi14: number | null;
};

export type TargetMonth = { day: string; target: number; price: number; firms: number };
export type TargetHistory = { ticker: string; months: TargetMonth[] };

type FeedHeadline = {
  title: string;
  publisher: string;
  published: string;
  url: string;
};
export type FeedFiling = { form: string; filed: string; items: string[]; url: string };
export type NewsFeed = {
  ticker: string;
  headlines: FeedHeadline[];
  filings: FeedFiling[];
};
