/**
 * The `navigate` tool's page button: an answer offering to open a page.
 *
 * AG-UI calls it a frontend tool — the model proposes, the client runs it —
 * and here running it is the reader's press, not the stream's: an answer that
 * moved the page under someone mid-sentence would be the assistant taking the
 * wheel. The server has already held the call to `chat/navigate.py`'s page
 * table, so what arrives is a page this shell has; the tab labels below are
 * that table's, and `tests/test_chat_navigate.py` keeps the two in step.
 */

import { useT } from "../shell/i18n";
import { inAppPath } from "../shell/inApp";
import { canonical, pageFor } from "../shell/pages";
import { useRoute } from "../shell/router";
import { phone } from "./GuideCard";

/** Each linkable tab's label key, by page slug and `?tab=` value. */
const TAB_LABELS: Record<string, Record<string, string>> = {
  today: {
    alerts: "today.tab_alerts",
    routines: "today.tab_routines",
    book: "today.tab_book",
    news: "today.tab_news",
    insiders: "today.tab_insiders",
    compare: "today.tab_compare",
    macro: "today.tab_macro",
    trends: "today.tab_trends",
  },
  portfolio: {
    overview: "portfolio.tab_overview",
    positions: "portfolio.tab_positions",
    risk: "portfolio.tab_alloc_risk",
    projection: "portfolio.tab_projection",
    tax: "portfolio.tab_realized_tax",
    dividends: "portfolio.tab_dividends",
    fees: "portfolio.tab_fees",
  },
  sentiment: {
    indices: "sentiment.indices_title",
    gauges: "sentiment.risk_title",
    rates: "sentiment.rates_title",
    inflation: "sentiment.inflation_title",
    rotation: "sentiment.rotation_title",
    factors: "sentiment.factors_title",
    cross: "sentiment.cross_title",
    positioning: "sentiment.positioning_title",
    crypto: "sentiment.crypto_title",
  },
  learn: {
    paths: "learn.tab_paths",
    glossary: "learn.tab_glossary",
  },
  review: {
    read: "review.tab_read",
    journal: "review.tab_journal",
  },
  plan: {
    profile: "profile.plan_tab_profile",
    goals: "profile.plan_tab_goals",
    rules: "profile.plan_tab_rules",
  },
  profile: {
    prefs: "profile.preferences",
    notify: "profile.notifications",
    mcp: "profile.connector_tab",
  },
};

const text = (value: unknown) => (typeof value === "string" ? value : "");

/**
 * "Open Portfolio · Tax", and the press that goes there. On a phone the drawer
 * steps aside afterwards, as the walkthrough's jump does: it is the whole
 * viewport there, and staying open would hide the page it just opened.
 */
export function PageLink({
  args,
  onLeave,
}: {
  args: Record<string, unknown>;
  onLeave: () => void;
}) {
  const t = useT();
  const { go } = useRoute();
  const page = pageFor(canonical(text(args.page)));
  const tab = text(args.tab);
  const ticker = text(args.ticker);
  const tabLabel = TAB_LABELS[page.slug]?.[tab];
  const name = ticker || t(page.label);
  const label = tabLabel
    ? t("chat.open_tab", { page: name, tab: t(tabLabel) })
    : t("chat.open_page", { page: name });
  const params: Record<string, string> = ticker ? { ticker } : tabLabel ? { tab } : {};
  return (
    <div className="ag-guide-acts ag-chat-goto">
      <button
        type="button"
        className="ag-chat-btn"
        onClick={() => {
          go(page.slug, params);
          if (phone()) onLeave();
        }}
      >
        {label}
      </button>
    </div>
  );
}

/** An answer's source: a web page, or one of the app's own documents. */
export type Source = { title: string; url: string; step?: string };

/**
 * One of the app's own documents an answer quoted, in its sources list.
 *
 * Titled by the tour step it is about, in the reader's language, when it is
 * the tour's copy; a methodology document keeps its own title. When it is
 * about one screen it opens that screen in place — a link to the app is not
 * a page to read in another tab — and on a phone the drawer steps aside.
 */
export function AppSource({
  source,
  onLeave,
}: {
  source: Source;
  onLeave: () => void;
}) {
  const t = useT();
  const { go } = useRoute();
  const key = source.step ? `tour.${source.step}_title` : "";
  const label = source.title || (key && t.has(key) ? t(key) : t("chat.app_guide"));
  const path = inAppPath(source.url);
  if (!path) return <span>{label}</span>;
  const target = new URL(path, "http://app"); // only its path and query are read
  return (
    <a
      className="ag-chat-a"
      href={path}
      onClick={(event) => {
        event.preventDefault();
        go(
          canonical(target.pathname.slice(1)),
          Object.fromEntries(target.searchParams),
        );
        if (phone()) onLeave();
      }}
    >
      {label}
    </a>
  );
}
