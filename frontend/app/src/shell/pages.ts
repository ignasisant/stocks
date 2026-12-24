/**
 * The page registry: one entry per screen, and the only place that knows them.
 *
 * `slug` is the URL segment. Where it differs from the path `stocks.navigation`
 * ships, that path is listed in `aliases` and resolves to the same page, so old
 * bookmarks and shared links keep working: Home is served at the root, and
 * Import at `import_transactions`. `tests/test_frontend_nav_parity.py` checks
 * that every path `stocks.navigation` ships is reachable here, so a page
 * renamed on one side and not the other fails a test instead of silently
 * landing on Home.
 *
 * `label` is an i18n key, never a string: the nav renders in two languages.
 *
 * Each page is imported lazily so opening Home does not download the tax
 * engine's tables. The shell is the entry and is always paid for; a page is
 * paid for when it is opened.
 *
 * Every entry file is named after its page rather than `Page.tsx`. Rollup names
 * a chunk (and the stylesheet it pulls in) after the module that produced it,
 * so eight files called `Page` ship as Page.js, Page2.js, Page3.js — unreadable
 * in a network tab, and a set of names that silently renumber when one page is
 * added.
 */

import { lazy, type LazyExoticComponent } from "react";

type Loader = () => Promise<{ default: () => React.ReactNode }>;

export type Page = {
  slug: string;
  label: string;
  icon: string;
  component: LazyExoticComponent<() => React.ReactNode>;
  /** The page's chunk, for `preload` — the same import `component` is lazy over. */
  load: Loader;
  /** Paths that also mean this page, so old bookmarks keep landing on it. */
  aliases?: string[];
  /** Hidden from the nav — reachable by URL only (the bank's allowlist). */
  hidden?: boolean;
  /**
   * The i18n key of the rail group this page sits under — the `section` of its
   * `stocks.navigation.DESTINATIONS` entry. Absent is the top group (Home),
   * which the rail draws with no header at all.
   */
  section?: string;
  /**
   * The query params that are this page's view — its tab, its filters — and
   * come back when the reader returns to it from the menu (`shell/viewMemory`).
   * Only these: a param that opens something over the page (`tour`, `chat`, a
   * bank's `code`) or names what to show (`ticker`) is never brought back.
   */
  remember?: readonly string[];
};

/** `component` and `load` from one import, so the two cannot name different chunks. */
function chunk(load: Loader): Pick<Page, "component" | "load"> {
  return { component: lazy(load), load };
}

export const PAGES: Page[] = [
  {
    slug: "home",
    label: "nav.home",
    icon: "home",
    ...chunk(() => import("../pages/home/Home")),
    // The default page is served at the root; `read()` in the router already
    // turns an empty path into this slug, and the alias is here so the parity
    // check can see that "" is covered.
    aliases: [""],
  },
  {
    // Top group, beside Home: the day's read is the other place a reader
    // starts from, not a portfolio or market tool.
    slug: "today",
    remember: ["tab"],
    label: "nav.today",
    icon: "wb_sunny",
    ...chunk(() => import("../pages/today/Today")),
  },
  {
    slug: "portfolio",
    remember: ["tab"],
    label: "nav.portfolio",
    section: "nav.section_portfolio",
    icon: "pie_chart",
    ...chunk(() => import("../pages/portfolio/Portfolio")),
  },
  {
    // Its «Historial» tab was Profile's "journal" (`router.MOVED`). The tab
    // is not remembered: links from Today, Sectors, Mi plan and Home promise
    // the read, and a menu tap after a look at the history would break that.
    slug: "review",
    remember: ["add", "sector", "w", "in", "v", "ret"],
    label: "nav.review",
    section: "nav.section_portfolio",
    icon: "swap_vert",
    ...chunk(() => import("../pages/review/Review")),
  },
  {
    // Was Profile's "iv" and "plan" tabs and the journal's rules;
    // `router.MOVED` lands those links on the matching tab here.
    slug: "plan",
    remember: ["tab"],
    label: "nav.plan",
    section: "nav.section_portfolio",
    icon: "flag",
    ...chunk(() => import("../pages/plan/Plan")),
  },
  {
    // What other people let this account read: invitations and read-only
    // books, one at `?grant=<id>`. The grant is not remembered — a menu tap
    // after a look at someone's book lands on the inbox.
    slug: "shared",
    label: "nav.shared",
    section: "nav.section_portfolio",
    icon: "group",
    ...chunk(() => import("../pages/shared/Shared")),
  },
  {
    slug: "import",
    label: "nav.import",
    section: "nav.section_portfolio",
    icon: "upload_file",
    ...chunk(() => import("../pages/import/Import")),
    aliases: ["import_transactions"],
  },
  {
    slug: "ticker",
    label: "nav.ticker",
    section: "nav.section_market",
    icon: "query_stats",
    ...chunk(() => import("../pages/ticker/Ticker")),
    // In the rail: without a ticker the page opens on its own picker, which
    // is a destination in its own right — and hiding it left a reader with no
    // way to look a symbol up except the search box.
  },
  {
    // Was Profile's "watch" tab; `router.MOVED` still lands that link here.
    // Under Market: it is the names a reader follows, not who they are.
    slug: "watchlist",
    label: "nav.watchlist",
    section: "nav.section_market",
    icon: "visibility",
    ...chunk(() => import("../pages/watchlist/Watchlist")),
  },
  {
    slug: "sentiment",
    remember: ["tab"],
    label: "nav.sentiment",
    section: "nav.section_market",
    icon: "speed",
    ...chunk(() => import("../pages/sentiment/Sentiment")),
  },
  {
    slug: "sector",
    remember: ["sector", "lens"],
    label: "nav.sector",
    section: "nav.section_market",
    icon: "donut_small",
    ...chunk(() => import("../pages/sector/Sector")),
  },
  {
    slug: "earnings",
    remember: ["view", "m"],
    label: "nav.earnings",
    section: "nav.section_market",
    icon: "calendar_month",
    ...chunk(() => import("../pages/earnings/Earnings")),
  },
  {
    // Its own group: a course in investing, not a tool over the reader's
    // book or the market, so it sits apart from both.
    slug: "learn",
    remember: ["tab", "lesson"],
    label: "nav.learn",
    section: "nav.section_learn",
    icon: "school",
    ...chunk(() => import("../pages/learn/Learn")),
  },
  {
    slug: "profile",
    remember: ["tab"],
    label: "nav.profile",
    section: "nav.section_account",
    icon: "account_circle",
    ...chunk(() => import("../pages/profile/Profile")),
  },
  {
    slug: "bank",
    label: "nav.bank",
    section: "nav.section_account",
    icon: "account_balance",
    ...chunk(() => import("../pages/bank/Bank")),
    // Hidden by default rather than hidden full stop: the feature is an
    // allowlist that fails closed, so the rail cannot offer it to everybody —
    // but `/me` says whether this reader is on that list, and `Layout` passes
    // the slug to `sections()` when it is. Still reachable by URL either way,
    // which is what the bank's redirect needs it to be.
    hidden: true,
  },
];

/**
 * The phone tab bar's four, by slug — `stocks.navigation.BOTTOM_NAV`, which is
 * what the DS mobile spec fits in a 360px row with legible labels. Every other
 * rail entry is behind the bar's "More". `tests/test_frontend_nav_parity.py`
 * holds the two lists together.
 */
export const BOTTOM = ["home", "today", "portfolio", "ticker"];

/**
 * The rail's entries under their headers, in registry order — the shape of
 * `stocks.navigation.sections()`. Consecutive pages sharing a section form one
 * group, so the order of `PAGES` is the order of the menu.
 */
export function sections(
  pages: Page[] = PAGES,
  /**
   * Slugs of hidden pages this reader may see after all — the bank, for an
   * account on its allowlist. Hidden is the default because the rail is drawn
   * before anyone knows who is reading; revealing is what the answer to that
   * question buys.
   */
  reveal: readonly string[] = [],
): { section?: string; pages: Page[] }[] {
  const groups: { section?: string; pages: Page[] }[] = [];
  for (const page of pages) {
    if (page.hidden && !reveal.includes(page.slug)) continue;
    const last = groups[groups.length - 1];
    if (last && last.section === page.section) last.pages.push(page);
    else groups.push({ section: page.section, pages: [page] });
  }
  return groups;
}

export function pageFor(slug: string): Page {
  return (
    PAGES.find((page) => page.slug === slug || (page.aliases ?? []).includes(slug)) ??
    PAGES[0]!
  );
}

/** The canonical slug for a path, so an old URL can be rewritten to the new one. */
export function canonical(slug: string): string {
  return pageFor(slug).slug;
}

const warmed = new Set<string>();

/**
 * Fetch a page's chunk before it is opened — on a link's hover or press, or
 * while the shell is idle — so the open itself draws from the module cache
 * rather than waiting on the network. Once per page: a chunk is a hashed,
 * immutable asset, and the browser keeps it. A fetch that fails is forgotten,
 * so the next intent tries again (the open would anyway).
 */
export function preload(slug: string, pages: Page[] = PAGES): void {
  const page =
    pages.find(
      (entry) => entry.slug === slug || (entry.aliases ?? []).includes(slug),
    ) ?? pages[0];
  if (!page || warmed.has(page.slug)) return;
  warmed.add(page.slug);
  page.load().catch(() => warmed.delete(page.slug));
}
