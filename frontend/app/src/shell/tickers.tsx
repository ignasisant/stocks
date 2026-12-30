/**
 * A ticker on screen is a logo and a link — everywhere, and in one request.
 *
 * The house rule is that a bare symbol is never enough: a reader scanning a
 * table recognises a mark long before they read four letters, and a symbol
 * with nowhere to click is a dead end. Getting that right per row would be
 * one `/ticker/{symbol}/profile` call per row, and a seventeen-name cohort
 * answering in seventeen requests is how a table gets itself rate limited —
 * which is what `/market/profiles` exists to prevent.
 *
 * So every cell asks this module, and this module asks the server once per
 * render pass: the registrations that happen while a table mounts are
 * collected and flushed together, in chunks the route will accept.
 *
 * Module-level rather than a context, because there is exactly one account per
 * document here — the session is resolved before anything renders and cannot
 * change without a reload, so a provider would be ceremony around a constant.
 * `seed()` exists for the one caller that is not a browser: a test.
 */

import { useEffect, useSyncExternalStore } from "react";

import { get } from "./api";
import { Link } from "./router";

export type Profile = {
  ticker: string;
  /**
   * What the stored label resolves to — an ISIN-keyed holding reads as its
   * ticker here. Optional because not every caller that builds one has it; the
   * cell prints `ticker` when it is missing.
   */
  symbol?: string;
  /** "" when no catalog this account has warmed knows the name. */
  name: string;
  /** null when nobody has a mark for it — a real answer, not a missing one. */
  logo: string | null;
  /** The asset kind, when the server has one on file without asking Yahoo. */
  asset?: string | null;
  is_crypto?: boolean;
  is_fund?: boolean;
  /** Yahoo's sector, when the server has one on file. */
  sector?: string | null;
};

/** The route's own cap. Asking for more is a 422, not a truncated answer. */
const CHUNK = 50;

const cache = new Map<string, Profile>();
// Neither name nor logo, but a sector or a kind on file: `useProfiles` groups by
// it, and a cell goes on drawing the bare symbol.
const nameless = new Map<string, Profile>();
// Asked and answered with nothing. Kept apart from `cache` so a symbol nobody
// has a logo for is not asked about again on every table that mentions it.
const answered = new Set<string>();
// Asked once and failed: the one retry has been spent.
const retried = new Set<string>();
const RETRY_MS = 4000;
const listeners = new Set<() => void>();
let queue = new Set<string>();
let scheduled = false;

// Counts the answers landed, for a reader of many tickers at once.
let landed = 0;

function announce() {
  landed += 1;
  for (const listener of listeners) listener();
}

/**
 * Put answers in the cache as if the server had sent them — for a test, which
 * renders to static markup and never runs the effect that would ask.
 */
export function seed(profiles: Profile[]): void {
  for (const profile of profiles) cache.set(profile.ticker.toUpperCase(), profile);
  announce();
}

/**
 * Ask for a ticker again: what it stands for has just changed (an import's code
 * was given its line), and the answer on file is from before.
 */
export function renew(ticker: string): void {
  const key = ticker.trim().toUpperCase();
  cache.delete(key);
  nameless.delete(key);
  answered.delete(key);
  request(key);
}

/** One batch's round trip; the cells it answers redraw as soon as it lands. */
async function ask(batch: string[]) {
  try {
    const answer = await get<{ profiles: Profile[] }>("/market/profiles", {
      tickers: batch.join(","),
    });
    for (const profile of answer.profiles) {
      if (profile.logo || profile.name) cache.set(profile.ticker, profile);
      else if (profile.sector || profile.is_fund || profile.is_crypto)
        nameless.set(profile.ticker, profile);
    }
  } catch {
    // A logo is decoration on a link that already works, but one failed
    // batch (a cold logo probe timing out) must not leave the whole page
    // bare for the session: it is asked once more, a few seconds on. A
    // second failure is marked answered so the page does not retry it on
    // every scroll, and the cells stay plain links.
    const fresh = batch.filter((ticker) => !retried.has(ticker));
    if (fresh.length) {
      for (const ticker of fresh) retried.add(ticker);
      setTimeout(() => fresh.forEach(request), RETRY_MS);
      for (const ticker of batch) if (!fresh.includes(ticker)) answered.add(ticker);
      return;
    }
  }
  for (const ticker of batch) answered.add(ticker);
  announce();
}

async function flush() {
  scheduled = false;
  const wanted = [...queue];
  queue = new Set();
  const batches: string[][] = [];
  for (let at = 0; at < wanted.length; at += CHUNK) {
    batches.push(wanted.slice(at, at + CHUNK));
  }
  // Side by side, not one after the other: a wide table's three batches used
  // to wait for each other, so its last rows got their marks three round
  // trips after its first. `ask` never throws.
  await Promise.all(batches.map(ask));
}

function request(ticker: string) {
  if (cache.has(ticker) || answered.has(ticker) || queue.has(ticker)) return;
  queue.add(ticker);
  if (scheduled) return;
  scheduled = true;
  // A macrotask, not a microtask: effects from one commit run before the
  // browser yields, so this collects a whole table's worth of cells rather
  // than the first one alone.
  setTimeout(flush, 0);
}

/**
 * The company name the cache already holds, without asking for it — for a
 * text search over rows whose cells have asked already. Null until it lands.
 */
export function cachedName(ticker: string): string | null {
  return cache.get(ticker.trim().toUpperCase())?.name ?? null;
}

/** Two letters to stand in for a mark nobody has: "MOODENG-EUR" reads "MO". */
export function initials(symbol: string): string {
  return symbol
    .replace(/[^A-Za-z0-9]/g, "")
    .slice(0, 2)
    .toUpperCase();
}

export function useTickerProfile(ticker: string): Profile | null {
  const key = ticker.trim().toUpperCase();
  const value = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => cache.get(key) ?? null,
    // The same read on the "server": this app never renders on one, and a
    // test rendering to static markup should see what the cache holds.
    () => cache.get(key) ?? null,
  );
  useEffect(() => {
    if (key) request(key);
  }, [key]);
  return value;
}

/**
 * What is known of a whole list, for a page that filters or groups it: asks
 * for each once, redraws as answers land, and hands back the lookup.
 */
export function useProfiles(tickers: string[]): (ticker: string) => Profile | null {
  const version = () => landed;
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    version,
    version,
  );
  const wanted = [...new Set(tickers.map((one) => one.trim().toUpperCase()))].join(",");
  useEffect(() => {
    for (const key of wanted.split(",")) if (key) request(key);
  }, [wanted]);
  return (ticker) => {
    const key = ticker.trim().toUpperCase();
    return cache.get(key) ?? nameless.get(key) ?? null;
  };
}

/**
 * The cell itself: the mark, the resolved symbol, the company's name, and the
 * link to its page — "ASML.AS — ASML Holding".
 *
 * The symbol printed is the *resolved* one (`symbol`), and the link carries the
 * stored label (`ticker`): an ISIN-keyed holding reads as the ticker a reader
 * recognises and still opens the page the ledger knows it by.
 *
 * `name` is on by default, because in a table the four letters are not enough —
 * and off for a compact context (a chip, a podium) where the row already says
 * who it is. `children` still replaces the whole label, as it always did.
 *
 * `className` is the caller's, because a table cell and a chip are the same
 * content at two sizes and the page owns its own spacing. `logo` is a mark the
 * payload already carried: it is used as-is and nothing is asked of the shell.
 * The logo carries an
 * empty alt: the symbol is right beside it, and a screen reader announcing
 * "Apple logo Apple" reads the name twice.
 */
/**
 * The mark alone: the logo on its plate, or the initials when the name has no
 * logo, nothing until the profile lands. For a place that is not a link — a
 * tooltip — and inside `TickerCell` for every one that is.
 */
export function TickerMark({
  profile,
  symbol,
}: {
  profile: Pick<Profile, "logo"> | null;
  /** What the initials are drawn from when there is no logo. */
  symbol: string;
}) {
  if (!profile) return null;
  return profile.logo ? (
    <img
      className="ag-tick-logo"
      src={profile.logo}
      alt=""
      loading="lazy"
      // Decoded off the main thread: forty marks landing at once must not
      // hold the frame the table is drawn in.
      decoding="async"
    />
  ) : (
    <span className="ag-tick-logo ag-tick-initials" aria-hidden="true">
      <span>{initials(symbol)}</span>
    </span>
  );
}

export function TickerCell({
  ticker,
  className,
  logo,
  name = true,
  children,
}: {
  ticker: string;
  className?: string;
  /** A same-origin mirror URL, where the payload carried one. */
  logo?: string | null;
  /** Print the company name after the symbol. Default on. */
  name?: boolean;
  children?: React.ReactNode;
}) {
  const fetched = useTickerProfile(logo ? "" : ticker);
  const profile = logo ? { symbol: ticker, name: "", logo } : fetched;
  const symbol = profile?.symbol || ticker;
  const company = profile?.name || "";
  return (
    <Link
      page="ticker"
      params={{ ticker }}
      className={className ? `ag-tick ${className}` : "ag-tick"}
      // The name is still the hover text where it is not printed.
      title={company && (!name || children) ? company : undefined}
    >
      <TickerMark profile={profile} symbol={symbol} />
      {children ?? (
        <>
          <span className="ag-tick-sym">{symbol}</span>
          {name && company && company.toUpperCase() !== symbol.toUpperCase() ? (
            <span className="ag-tick-name"> — {company}</span>
          ) : null}
        </>
      )}
    </Link>
  );
}
