/**
 * What `/api/v1/earnings` sends, and the pure arithmetic the two views share.
 *
 * Dates stay strings the whole way through. The API quotes a print as a plain
 * ISO day with no time and no zone; parsing one into a `Date` to compare it
 * against a cell is how a report lands on the wrong square for a reader east of
 * UTC. The grid therefore builds its cells as ISO keys and matches on them.
 *
 * The month arithmetic mirrors `stocks.data.earnings.add_months` /
 * `month_weeks` (stdlib `Calendar(firstweekday=0).monthdatescalendar`): weeks
 * run Monday-first and spill into the adjacent months, which is why a month can
 * draw four, five or six rows.
 */

export type CalendarEvent = {
  ticker: string;
  /** Reporting date, ISO. Null when the feed knows the name but not the day. */
  date: string | null;
  /** Days from today; 0 is a print due today. */
  days_until: number | null;
};

export type CalendarResult = {
  ticker: string;
  date: string;
  eps_estimate: number | null;
  reported_eps: number | null;
  surprise_pct: number | null;
  /** Null when there was nothing to compare — neutral, never a miss. */
  beat: boolean | null;
};

/** A filing date the account's tax residence imposes. */
export type TaxDeadline = {
  /** Catalog stem: `earnings.tax_<key>` names it, `…_body` explains it. */
  key: string;
  date: string;
  /** Negative once it has passed. */
  days_until: number;
  /** The tax year it concerns, as the jurisdiction writes it: "2025/26". */
  year: string;
  /** The day varies (by département, by canton): printed as "around". */
  approximate: boolean;
  /** Due within the next 30 days — the page leads with it. */
  remind: boolean;
};

/**
 * An ex-dividend date on a name the book holds, or held when it went ex.
 *
 * Past ones are what the ledger's shares were entitled to — an estimate from
 * Yahoo's per-share history, drawn whether or not a statement booked the
 * cash. An upcoming one is the next date Yahoo has declared, priced at the
 * LAST payment on today's position, since the date is published first — or,
 * `projected`, one nobody has declared yet: last year's ex-date moved forward
 * 52 weeks.
 */
export type CalendarDividend = {
  ticker: string;
  /** Ex-dividend date, ISO — not the pay date. */
  date: string;
  /** Negative once it went ex. */
  days_until: number;
  per_share: number | null;
  shares: number | null;
  /** per_share × shares, gross, in `currency`. */
  amount: number | null;
  currency: string | null;
  /** Not declared: a guess from last year's schedule. */
  projected: boolean;
  /** The account's reporting currency, which `amount_base` is in. */
  base_currency: string | null;
  /**
   * `amount` in `base_currency`: at the ex-date's rate once it went ex, at
   * today's while it is ahead. Null when no rate could be had.
   */
  amount_base: number | null;
  /**
   * The share withheld at source, read off the book's own statements: 0.15 is
   * 15%. Null when no statement ever printed one — never a promise of 0%.
   */
  withholding: number | null;
  /** Read from this name's payments, or borrowed from its currency's. */
  withholding_basis: "ticker" | "currency" | null;
};

/**
 * A loss sold inside the tax residence's repurchase rule, and the first day
 * buying the name back stops deferring it. Only the part no earlier buy-back
 * already blocked is here; a loss fully blocked has no day left to wait for.
 */
export type RepurchaseWindow = {
  ticker: string;
  /** When the loss was sold, ISO. */
  sell_date: string;
  /** The first free day, ISO — where the chip goes. */
  date: string;
  days_until: number;
  /** The loss still exposed, in `currency`. */
  loss: number;
  currency: string;
  /** The rule: "2m" (Spain), "30d" (US, Canada) or "28d" (Ireland). */
  window: string;
};

/** A Fed or ECB rate-decision day, from a schedule published a year ahead. */
export type CentralBankDecision = {
  bank: "fed" | "ecb";
  date: string;
  /** Negative once it passed. */
  days_until: number;
};

/** The book's buys or sells of one name on one day, every fill summed. */
export type CalendarTrade = {
  ticker: string;
  date: string;
  /** Negative: trades are always behind. */
  days_until: number;
  side: "buy" | "sell";
  quantity: number;
  /** Average fill price, in `currency`. */
  price: number | null;
  /** quantity × price, before fees, in `currency`. */
  amount: number;
  fee: number;
  currency: string;
  /** Sells only: what the matched lots realised, in `base_currency`. */
  gain: number | null;
  base_currency: string | null;
};

/**
 * A payout the statements booked, on the day the cash landed — unlike
 * `CalendarDividend`, which is the ex-date and an estimate.
 */
export type CalendarPayment = {
  ticker: string;
  /** The pay date, ISO. */
  date: string;
  days_until: number;
  gross: number;
  withheld: number;
  /** gross − withheld: what reached the account. */
  net: number;
  currency: string;
  /** A return of capital: lowers the shares' cost, not income. */
  capital: boolean;
  base_currency: string | null;
  /** `net` at the pay date's rate; null when no rate could be had. */
  net_base: number | null;
};

/** A day an exchange something on the calendar trades on is shut, or shuts early. */
export type MarketHoliday = {
  venue: "us" | "xetra" | "bme" | "lse";
  date: string;
  days_until: number;
  /** All day, or a half session. */
  kind: "closed" | "early";
};

/**
 * A chip the reader clicked, for the dialog that explains it. One union, so a
 * grid holds a single piece of state and one dialog serves every kind.
 */
export type EventPick =
  | { kind: "result"; item: CalendarResult }
  | { kind: "print"; item: CalendarEvent }
  | { kind: "dividend"; item: CalendarDividend }
  | { kind: "tax"; item: TaxDeadline }
  | { kind: "rebuy"; item: RepurchaseWindow }
  | { kind: "bank"; item: CentralBankDecision }
  | { kind: "trade"; item: CalendarTrade }
  | { kind: "payment"; item: CalendarPayment }
  /** Every venue shut or shortened on one day: one marker, one dialog. */
  | { kind: "holiday"; item: MarketHoliday[] };

export type EarningsCalendar = {
  upcoming: CalendarEvent[];
  results: CalendarResult[];
  /** `portfolio`, `favorites`, then one per watchlist tag. Empty sets are gone. */
  groups: Record<string, string[]>;
  /** Watchlist names that never report: coins and funds. */
  skipped: string[];
  /** The tax residence the deadlines below are for. */
  jurisdiction: string | null;
  tax_deadlines: TaxDeadline[];
  /** Oldest first; funds included, since they pay without reporting. */
  dividends: CalendarDividend[];
  /** Soonest first. Empty where the residence has no such rule. */
  repurchase_windows: RepurchaseWindow[];
  /** Oldest first; the whole published schedule, past days included. */
  central_banks: CentralBankDecision[];
  /** The ledger's buys and sells, last two years, oldest first. */
  trades: CalendarTrade[];
  /** Booked dividends and returns of capital, on their pay dates. */
  payments: CalendarPayment[];
  /** Closures of the exchanges the watchlist trades on, oldest first. */
  market_holidays: MarketHoliday[];
  /**
   * Each open position's share of the book, as a fraction. Absent on a payload
   * cached before it shipped, and empty when prices were not to be had: the
   * page then says nothing about weight rather than guessing.
   */
  weights?: Record<string, number>;
};

/**
 * What `/api/v1/earnings/{symbol}/result` sends: one past print, broken down.
 *
 * Ratios are fractions (0.183 is 18.3%), as `stocks.data.earnings` computes
 * them; `price_reaction` alone is a percentage, like `surprise_pct`. Every
 * comparison the tiles print (YoY, bps, TTM, the GAAP gap) arrives computed,
 * so the dialog does no arithmetic of its own.
 */
export type QuarterFigures = {
  /** Fiscal quarter end, ISO — not the report date. */
  end: string;
  revenue: number | null;
  gross_profit: number | null;
  operating_income: number | null;
  net_income: number | null;
  pretax_income: number | null;
  tax_provision: number | null;
  rnd: number | null;
  diluted_eps: number | null;
  diluted_shares: number | null;
  gross_margin: number | null;
  operating_margin: number | null;
  net_margin: number | null;
  rnd_intensity: number | null;
  tax_rate: number | null;
  revenue_yoy: number | null;
  revenue_qoq: number | null;
};

export type QuarterBreakdown = {
  quarter: QuarterFigures;
  revenue_ttm: number | null;
  net_income_yoy: number | null;
  /** Up is dilution — the bad direction. */
  shares_yoy: number | null;
  gross_margin_bps: number | null;
  operating_margin_bps: number | null;
  net_margin_bps: number | null;
};

/** Sell-side consensus for one period — never company guidance. */
export type ConsensusPeriod = {
  /** "0q", "+1q", "0y" or "+1y". */
  period: string;
  eps_avg: number | null;
  eps_low: number | null;
  eps_high: number | null;
  eps_growth: number | null;
  eps_analysts: number | null;
  rev_avg: number | null;
  rev_low: number | null;
  rev_high: number | null;
  rev_growth: number | null;
  rev_analysts: number | null;
  currency: string | null;
  currency_prefix: string;
};

export type ResultDetailData = {
  ticker: string;
  name: string;
  logo: string | null;
  date: string;
  /** Null when the feed has no figures for that date. */
  result: CalendarResult | null;
  price_reaction: number | null;
  /** Filed and matched / statements exist but not this quarter's / none at all. */
  quarter_state: "matched" | "pending" | "none";
  currency: string | null;
  currency_prefix: string;
  breakdown: QuarterBreakdown | null;
  /** Newest first, up to five. */
  trend: QuarterFigures[];
  eps_gaap_gap: number | null;
  /** Every print the feed carries for the name, newest first. */
  history: CalendarResult[];
  outlook: ConsensusPeriod | null;
  outlook_periods: ConsensusPeriod[];
  /** The breakdown fetch failed this time; the headline still stands. */
  unavailable: boolean;
};

/** A print this close is the one the page warns about up front. */
const IMMINENT_DAYS = 7;

export function isSoon(event: CalendarEvent): boolean {
  return event.days_until !== null && event.days_until <= IMMINENT_DAYS;
}

export type Day = {
  iso: string;
  day: number;
  /** False for the spill from the previous or next month — drawn dimmed. */
  inMonth: boolean;
  today: boolean;
  /** Before today: the grid dims what has already happened. */
  past: boolean;
};

function isoDay(year: number, month: number, day: number): string {
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

export function today(now = new Date()): string {
  return isoDay(now.getFullYear(), now.getMonth() + 1, now.getDate());
}

/** Shift a (year, month) by `delta` months, wrapping the year. Pure. */
export function addMonths(
  year: number,
  month: number,
  delta: number,
): [number, number] {
  const index = year * 12 + (month - 1) + delta;
  return [Math.floor(index / 12), (index % 12) + 1];
}

/** Weeks (Monday first) of days covering the month, adjacent spill included. */
export function monthWeeks(year: number, month: number, now: string): Day[][] {
  const first = new Date(year, month - 1, 1);
  // getDay() is Sunday-first; (day + 6) % 7 makes Monday 0, which is the
  // weekday order the header row and `month_weeks` both use.
  const cursor = new Date(year, month - 1, 1 - ((first.getDay() + 6) % 7));
  const last = new Date(year, month, 0);
  const weeks: Day[][] = [];
  do {
    const week: Day[] = [];
    for (let i = 0; i < 7; i += 1) {
      const key = isoDay(cursor.getFullYear(), cursor.getMonth() + 1, cursor.getDate());
      week.push({
        iso: key,
        day: cursor.getDate(),
        inMonth: cursor.getMonth() + 1 === month && cursor.getFullYear() === year,
        today: key === now,
        past: key < now,
      });
      cursor.setDate(cursor.getDate() + 1);
    }
    weeks.push(week);
  } while (cursor <= last);
  return weeks;
}

/** Index events or results by their ISO day; anything undated is dropped. */
export function byDate<T extends { date: string | null }>(
  items: T[],
): Map<string, T[]> {
  const grouped = new Map<string, T[]>();
  for (const item of items) {
    if (item.date === null) continue;
    const bucket = grouped.get(item.date);
    if (bucket) bucket.push(item);
    else grouped.set(item.date, [item]);
  }
  return grouped;
}

/**
 * The windows still running on `iso`: sold that day or before, not yet free.
 * Buying the name back on such a day would defer its loss, so the grids shade
 * the whole stretch from the sale up to the chip that ends it.
 */
export function blocking(windows: RepurchaseWindow[], iso: string): RepurchaseWindow[] {
  // Most books have no open window: every cell then shares one empty list.
  if (windows.length === 0) return NONE;
  return windows.filter((w) => w.sell_date <= iso && iso < w.date);
}

const NONE: RepurchaseWindow[] = [];

/**
 * The tickers the picked filters allow — a UNION, not an intersection.
 *
 * Picking Portfolio and Favorites asks for the names in either: a reader
 * narrowing by two groups is widening the net, and an intersection would hide
 * every favourite they do not own. Null means nothing is picked, which is
 * everything rather than nothing.
 */
export function allowed(
  groups: Record<string, string[]>,
  picked: string[],
): Set<string> | null {
  if (picked.length === 0) return null;
  const names = new Set<string>();
  for (const key of picked) for (const ticker of groups[key] ?? []) names.add(ticker);
  return names;
}

export function only<T extends { ticker: string }>(
  items: T[],
  names: Set<string> | null,
): T[] {
  return names === null ? items : items.filter((item) => names.has(item.ticker));
}

/** How many days ahead the strip over the calendar looks, the last included. */
const STRIP_DAYS = 7;

/** "2026-12" as [2026, 12]; null for anything that is not a month. */
export function parseMonth(value: string | null | undefined): [number, number] | null {
  const match = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(value ?? "");
  return match ? [Number(match[1]), Number(match[2])] : null;
}

export function monthKey(year: number, month: number): string {
  return `${year}-${String(month).padStart(2, "0")}`;
}

/** Months from the one `now` falls in to (year, month): negative is behind. */
export function monthsFrom(now: string, year: number, month: number): number {
  return year * 12 + month - (Number(now.slice(0, 4)) * 12 + Number(now.slice(5, 7)));
}

/** The book's share of a name, or null when it is not held or not priced. */
export function weightOf(
  weights: Record<string, number> | undefined,
  ticker: string,
): number | null {
  const weight = weights?.[ticker];
  return weight === undefined || !Number.isFinite(weight) ? null : weight;
}

/** What the strip covers: due today up to `STRIP_DAYS` from now. */
export function within(daysUntil: number | null): boolean {
  return daysUntil !== null && daysUntil >= 0 && daysUntil <= STRIP_DAYS;
}

/**
 * How far back the "latest reports" block looks, and how many it shows.
 *
 * A mirror of the seven days ahead would sit empty most of a quarter — a book
 * reports in a few weeks' burst, then nothing for two months — so it reaches a
 * month back, newest first, five at most: one row on a desktop card.
 */
const RECENT_DAYS = 30;
const RECENT_MAX = 5;

/**
 * The latest prints, newest first: the last `RECENT_DAYS`, `RECENT_MAX` at
 * most.
 *
 * Results carry no `days_until`, so the window is cut on ISO days built from
 * the reader's own clock — the way `today()` is — and never by parsing a print
 * into a `Date`. The API keeps results strictly before today; a print due
 * today is still upcoming.
 */
export function recent(results: CalendarResult[], now = new Date()): CalendarResult[] {
  const back = new Date(now.getFullYear(), now.getMonth(), now.getDate() - RECENT_DAYS);
  const from = isoDay(back.getFullYear(), back.getMonth() + 1, back.getDate());
  const until = today(now);
  return results
    .filter((result) => result.date >= from && result.date < until)
    .sort((a, b) => (a.date > b.date ? -1 : a.date < b.date ? 1 : 0))
    .slice(0, RECENT_MAX);
}

/** The sum of the book's weights over the prints due, null when none is known. */
export function weighed(
  events: CalendarEvent[],
  weights: Record<string, number> | undefined,
): number | null {
  const known = events
    .map((event) => weightOf(weights, event.ticker))
    .filter((weight): weight is number => weight !== null);
  return known.length === 0 ? null : known.reduce((sum, weight) => sum + weight, 0);
}

/** The kinds the calendar's legend filters by, in the order a cell stacks them. */
export type Kind = "tax" | "banks" | "earnings" | "trades" | "dividends" | "markets";

/**
 * How many dates of each kind the account has, for the legend's counts.
 *
 * The names a group filter allows cut the name-bound kinds; deadlines, buy-back
 * windows, rate decisions and holidays are the reader's or the market's, and
 * count whatever is picked. A payout is the cash an ex-date promised, so both
 * share the dividends pill.
 */
export function kindCounts(
  data: EarningsCalendar,
  names: Set<string> | null,
): Record<Kind, number> {
  const count = (items: { ticker: string }[]) => only(items, names).length;
  return {
    tax: data.tax_deadlines.length + data.repurchase_windows.length,
    banks: data.central_banks.length,
    earnings: count(data.upcoming) + count(data.results),
    trades: count(data.trades ?? []),
    dividends: count(data.dividends) + count(data.payments ?? []),
    markets: (data.market_holidays ?? []).length,
  };
}
