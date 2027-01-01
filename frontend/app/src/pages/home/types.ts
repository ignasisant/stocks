/**
 * The `/api/v1` payloads this page reads, transcribed from `schemas/`.
 *
 * `null` is load-bearing in every one of these: an unpriced position has no
 * value, a book with no history has no basket move, a name sitting on its
 * 52-week high has no distance from it. The types keep that distinction so the
 * renderer cannot quietly turn one into a zero.
 */

import type { CloseRow } from "../../api.gen";
import type { Line } from "../../chat/chart";

export type {
  CloseRow,
  Position,
  Positions,
  Performance,
  WatchlistEntry,
} from "../../api.gen";

export type DailyCard = {
  day: string | null;
  headline: string | null;
  bullets: string[];
  focus: string[];
  as_of: string | null;
  lang: string | null;
  /** llm | computed — a computed card is built from triggers, not written. */
  source: string | null;
  action_day: string;
  fresh: boolean;
  /** Epoch seconds it was written — the clock in "Today · 09:14". */
  generated: number | null;
  /**
   * A briefing is being written right now. With a headline, that headline is
   * the computed stand-in shown meanwhile; without one, the reader pressed
   * Regenerate and the old card is already gone. Poll until it turns false.
   */
  pending: boolean;
  /**
   * The lines, each with the trigger it is about — the text of `bullets`,
   * keyed so each can open its own analysis. Empty on a card stored before
   * keys existed.
   */
  items: DailyItem[];
  /** A computed stand-in the server may still replace with a written card. */
  upgradable: boolean;
  /** Keys of the lines whose analysis is already written (reading it is free). */
  analysed: string[];
  /**
   * What the card's job could not check today (rules, theses, SEC filings),
   * in the card's language. Null when it read everything.
   */
  gaps_note?: string | null;
  /** The chat conversation the card is filed in — what "Ask" opens. */
  thread?: string | null;
  /**
   * The Portfolio section: the book against the index, computed. Null for a
   * watchlist-only account, a card stored before sections, or a day the
   * index could not be downloaded.
   */
  book?: DailyBook | null;
  /**
   * The reader's brief answered, a section per thing asked, in their order.
   * When there are any they are the card: the fired alerts above them and
   * nothing else (no Portfolio, no Worth a look).
   */
  sections?: DailySection[];
  /**
   * Where the brief stands on this card: "" — none, the default card;
   * "pending" — the default card on screen while it is answered; "written" —
   * `sections` answer it; "missed" — no model answered it today, so the card
   * fell back to the default.
   */
  brief?: "" | "pending" | "written" | "missed";
};

export type DailyItem = {
  key: string;
  /** The trigger's kind; empty for a context line with nothing behind it. */
  kind: string;
  line: string;
  tickers: string[];
  /** alerts — an alert of the reader's own fired; watch — everything else. */
  section?: "alerts" | "watch";
  /** The page that resolves it, a shell path with its query (`/review`,
   * `/plan?tab=goals`); empty for a context line. */
  go?: string;
};

type DailyBookRow = {
  window: "day" | "week" | "month";
  /** Percent, already ×100: 0.8 is +0.8%. */
  pct: number | null;
  /** The move in the book's currency. */
  amount: number | null;
  index_pct: number | null;
};

export type DailyBook = {
  /** The index's display name, "S&P 500". */
  index: string;
  currency: string;
  rows: DailyBookRow[];
  /** The month drawn: the book and the index as growth from 100. */
  chart: Line[];
  /** Who made the day's move; absent on a card built before it existed. */
  attribution?: DailyAttribution | null;
};

export type DailyContribution = {
  ticker: string;
  /** The position's day in the book's currency. */
  amount: number;
  /** Its price move, already ×100. */
  pct: number | null;
  /** Its share of the book's day, in percentage points. */
  pp: number | null;
  weight_pct: number | null;
};

export type DailyAttributionBlock = {
  /** A sector of single names, a fund on its own, or the coins. */
  kind: "sector" | "fund" | "crypto";
  /** The sector's Yahoo spelling, the fund's ticker, or "Crypto". */
  label: string;
  amount: number;
  pp: number | null;
  tickers: string[];
};

type DailyExplained = {
  ticker: string;
  pct: number | null;
  /** How many of its own daily standard deviations the move is. */
  sigmas: number;
  etf: string;
  etf_pct: number;
  verdict: "sector" | "company";
};

export type DailyAttribution = {
  amount: number;
  /** The largest contributions each way, up to three. */
  up: DailyContribution[];
  down: DailyContribution[];
  /** Every block, the largest move first; they sum to `amount`. */
  blocks: DailyAttributionBlock[];
  /** The card's day minus the positions' sum, when they differ. */
  gap: number | null;
  /** Positions whose 0 % is yesterday's bar repeated. */
  stale: string[];
  /** Moves past two of their own deviations, against their sector ETF. */
  explained: DailyExplained[];
  /** The last sessions against the index, day by day. */
  alpha: {
    sessions: { date: string; book: number; index: number }[];
    ahead: number;
    excess_pp: number;
  } | null;
};

export type DailySection = {
  /** A few words naming what was asked. */
  title: string;
  /** Which lines of the brief it answers, from 1. */
  asks: number[];
  lines: DailyItem[];
  chart: { window: string; rebased: boolean; series: Line[] } | null;
};

/**
 * `POST /daily/analysis?key=` — the comparison behind one line of the card.
 * The prose is audited against the evidence the server fetched; the tables
 * are computed from that same evidence, cells already formatted in the card's
 * language.
 */
export type DailyAnalysis = {
  key: string;
  day: string | null;
  /** llm | computed — computed when no model answered. */
  source: string | null;
  verdict: string;
  points: { title: string; text: string }[];
  tables: DailyTable[];
  as_of: string | null;
};

export type DailyTable = {
  title: string;
  /** Headers, the name column first — one more than each row's cells. */
  columns: string[];
  rows: DailyRow[];
  note: string;
};

type DailyRow = {
  /** Drawn as a ticker cell (logo + link); null for a label-only row. */
  ticker: string | null;
  /** The name beside the ticker, or the row's whole name when it has none. */
  label: string;
  cells: string[];
  /** The row the analysis is about. */
  highlight: boolean;
};

export type Mover = {
  ticker: string;
  pct: number;
  /**
   * Day window only: whether the name's market is quoting now. False greys the
   * figure — the last completed session, real but not moving. Null otherwise.
   */
  active?: boolean | null;
  /**
   * Day window only: the name is in US premarket, and `pct` is its last
   * session compounded with the premarket move on top of it.
   */
  premarket?: boolean;
  /**
   * Day window only: the premarket move alone, off the last close, for a name
   * quoting in US premarket. What the card's "pre only" reading prints.
   */
  pre_pct?: number | null;
  /**
   * Day window only: the name's own exchange is in its regular session now.
   * Narrower than `active`, which a US name is all through extended hours.
   */
  in_session?: boolean | null;
};

export type Movers = {
  window: string;
  /** Currency `amount` is counted in. */
  base: string;
  gainers: Mover[];
  losers: Mover[];
  /** The whole book over the same window; null when the history misses it. */
  basket: number | null;
  /** The same move in money — what the tile leads with. */
  amount: number | null;
  positions: number;
  /** Positions the basket could not measure: no price, or no FX path. */
  unpriced: number;
  /**
   * Day window only: shut names whose quote has not come in yet. No day move,
   * so on neither side and out of `amount` — not a flat day.
   */
  waiting?: number;
  /** Which session these figures are from; off-hours, the last completed one. */
  as_of: string | null;
  /**
   * Day window only: when the oldest price still moving was read (ISO, UTC).
   * Null when every market in the book is shut.
   */
  quoted_at?: string | null;
};

/**
 * Whether a day figure on screen is live, and what to say when it is not.
 *
 * `note` is a catalog key stem, so the wording stays each page's own — the
 * server decides the state, the page decides the sentence.
 */
export type MarketStatus = {
  as_of: string;
  us_open: boolean;
  us_extended: string | null;
  note: string | null;
};

export type Extreme = {
  ticker: string;
  price: number;
  edge: string;
  /** Null means at or beyond the edge — not 0% away from it. */
  distance: number | null;
};

export type Extremes = {
  extremes: Extreme[];
  /** Held + favourites scanned; 0 means there was nothing to scan at all. */
  scanned: number;
};

export type Summary = {
  base: string;
  /** The book is the example one: every figure below it is invented. */
  demo: boolean;
  cost: number;
  value: number;
  pnl: number;
  pnl_pct: number | null;
  positions: number;
  unpriced: number;
  /** Basis of the unpriced rows: the headline holds them at it. */
  unpriced_cost?: number;
  /** Valued at the last kept close because Yahoo refused the download. */
  stale?: string[];
  /**
   * All-time result of closed sales, FIFO-matched, in the reporting currency.
   * Null for a book that has never sold: no sale is not a result of zero.
   * NOT the tax report's realised figure — that one replays under the
   * jurisdiction's own currency and matching rule.
   */
  realized: number | null;
  realized_cost: number | null;
};

export type Transaction = {
  id: number | null;
  date: string;
  ticker: string;
  action: string;
  quantity: number;
  price: number;
  currency: string;
  fee: number;
  note: string;
  /**
   * The cash moved, in `Transactions.base` at the trade date's ECB rate. Null
   * for a split or transfer (no cash) and for a date with no rate.
   */
  amount?: number | null;
  /** A staking or learn reward, not a purchase. */
  reward?: boolean;
};

export type Transactions = {
  total: number;
  transactions: Transaction[];
  /** Currency every row's `amount` is counted in. */
  base?: string | null;
};

/**
 * `/portfolio/dividends/unbooked` — one dividend the shares were entitled to
 * that no ledger row answers for. An estimate: gross, dated by the ex-date.
 */
export type UnbookedDividend = {
  ticker: string;
  ex_date: string;
  per_share: number;
  shares: number;
  currency: string;
  gross: number;
  /** `gross` in `UnbookedDividends.base` at the ex-date's rate, or null. */
  amount: number | null;
};

export type UnbookedDividends = {
  base: string;
  total: number;
  payments: UnbookedDividend[];
  /** False: Yahoo was not asked or did not answer — nobody checked. */
  available: boolean;
};

/**
 * `/home/closes` — one watchlist row: the last daily close, the day move
 * close-to-close (re-read from a quote only where the exchange is shut), and
 * what the same year of closes says besides — the month, a 52-week edge, how
 * odd today's move is, and how far the reader's own buy rules are.
 */
export type Closes = { rows: CloseRow[] };

/**
 * `/portfolio/history` — one point per day. Every figure is nullable and means
 * it: a day with no injected reference is not a day worth zero.
 */
export type History = {
  base: string;
  window: string;
  points: {
    date: string;
    injected: number | null;
    value: number | null;
    pnl_pct: number | null;
    twr: number | null;
    /** The book's own money in SPY since its first day, with `index=true`. */
    in_index?: number | null;
  }[];
  missing: string[];
};

/**
 * One stop on the guided tour, as `/onboarding` reports it.
 *
 * The first-run card reads these for one thing only: where a capability is
 * switched on. `path` is the page's URL path — `""` is the default page, and
 * `null` means the target is not a page at all (the assistant is a drawer).
 * No copy crosses the wire; the step names its catalog keys and the client
 * already has the catalog.
 */
export type TourStep = {
  id: string;
  icon: string;
  path: string | null;
  params: Record<string, string>;
  /** Registry-shaped state the step wants on arrival (`profile_tab`, …). */
  session: Record<string, string>;
  gated: boolean;
  /** Null for a step that is nothing to switch on — a page is a page. */
  done: boolean | null;
  title_key: string;
  body_key: string;
  cta_key: string | null;
};

/**
 * `/onboarding` — the registry behind the tour, the what's-new modal and this
 * page's first-run card, in one call because they are one account state.
 *
 * `news` is left out of this transcription on purpose: the cards are the
 * shell's modal (`shell/Tour.tsx`), and a type here would be a second, drifting
 * copy of something this page never draws.
 */
export type Onboarding = {
  version: string;
  seen_version: string | null;
  tour_done: boolean;
  steps: TourStep[];
  /**
   * Whether the caller is a signed-in account rather than a guest. Optional so
   * a client talking to an API that predates it falls back to the session.
   */
  signed_in?: boolean;
  /** login | import | plan | ai | notify — the four connectable capabilities. */
  setup: Record<string, boolean>;
  /** search | ask | watchlist — the three that need no setup at all. */
  explore: Record<string, boolean>;
};

/** `GET /home/market`: the Pulse compressed to one strip. */
export type MarketWindow = "day" | "week" | "month";

export type MarketTile = {
  /** The catalog slug: sp500, nasdaq, vix, us10y… */
  key: string;
  symbol: string;
  group: string;
  /** `percent` changes are fractions; `basis_points` are already ×100. */
  unit: "percent" | "basis_points";
  value: number | null;
  changes: Partial<Record<MarketWindow, number>>;
  /** +1 a rise is good news for a holder, -1 bad (VIX, yields), 0 neither. */
  welcome: number;
  /** `sm.trend_state`: up / turning_up / turning_down / down / unknown. */
  state: string | null;
  /** The VIX's place in its own year, 0–100. */
  percentile: number | null;
  linkable: boolean;
  /** The last sessions' levels, oldest first, for the tile's minichart. */
  spark?: number[];
  as_of: string | null;
};

export type MarketGlance = {
  score: number | null;
  regime: string;
  run: number | null;
  history: number[];
  tiles: MarketTile[];
  breadth: { hits: number; total: number; window: number } | null;
  as_of: string | null;
  unavailable: string | null;
};
