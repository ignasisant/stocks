/**
 * The opening screen: what the assistant can do, and three ways in.
 *
 * An empty scroll region and a placeholder said nothing — not that the
 * assistant can see the reader's own book, not that it reads a pasted link.
 * The ticker count is the line that proves the first claim, so it is counted
 * from the account rather than written into the copy.
 *
 * Two requests, and only ever for an empty thread. `/portfolio/positions` is
 * the priced one, which is why it is not fetched when there is a conversation
 * to draw instead: it decides which suggestions are worth offering, and a
 * fresh account offered "Am I beating the S&P?" is offered a question nothing
 * can answer.
 *
 * The capability rows do not mention dropping a statement into the chat. That
 * is the one line on this screen the React drawer cannot honour — see the
 * note in `Composer.tsx`.
 */

import { get } from "../shell/api";
import { useT } from "../shell/i18n";
import { Icon } from "../shell/Icon";
import { useRoute } from "../shell/router";
import { useApi } from "../shell/useApi";
import { Glyph } from "../ui/Glyph";
import { phone } from "./GuideCard";
import { CAP_PATHS, CapGlyph } from "./icons";
import { Inline } from "./markdown";
import type { Conversation } from "./types";

/**
 * Both sets open on how to get the most out of the app, answered from the
 * tour and the methodology documents (`chat/knowledge.py`).
 *
 * With a ledger behind it the assistant's best trick is the reader's own book,
 * so those are the questions the opening screen offers next — one per thing
 * the app works out rather than the model: the book against an index, the
 * losses the tax engine would offset, and a position sized to a weight — plus
 * how to reach that book from another AI app over MCP, answered from the same
 * documents as the first. Each is worded to open its own surface under
 * the answer (`tests/test_chat_starters_gates.py`). A fresh account has no
 * ledger and would be offered four questions it cannot answer, so it gets the
 * watchlist set instead — live quotes and the earnings calendar work with no
 * import at all. It names no ticker: the starter watchlist is the reader's
 * chosen focus, and a suggestion to buy one of its crypto pairs read as advice
 * nobody asked for.
 */
const BOOK = [
  "chat.starter_howto",
  "chat.starter_benchmark",
  "chat.starter_mcp",
  "chat.starter_harvest",
  "chat.starter_rebalance",
];
/**
 * What the page the reader came from adds in front of the general set: two
 * questions about the thing on screen. Pages not listed add none.
 */
const PAGE: Record<string, string[]> = Object.fromEntries(
  ["today", "portfolio", "review", "ticker", "sector", "earnings"].map((page) => [
    page,
    [`chat.starter_${page}_1`, `chat.starter_${page}_2`],
  ]),
);
/**
 * A ticker page's two questions, by what the symbol is. Results and rivals
 * are a company's: asked of a coin, a fund or an index they are questions
 * with no answer, so each of those gets its own pair.
 */
const TICKER = {
  stock: ["chat.starter_ticker_1", "chat.starter_ticker_2"],
  coin: ["chat.starter_coin_1", "chat.starter_coin_2"],
  fund: ["chat.starter_fund_1", "chat.starter_fund_2"],
  index: ["chat.starter_index_1", "chat.starter_index_2"],
} as const;
type TickerFamily = keyof typeof TICKER;

/** Same shape as `stocks.data.crypto.split_pair`: BTC-EUR, never BRK-B. */
const PAIR = /^[A-Z0-9]{2,10}-(?:USD|EUR|GBP)$/;

/**
 * Which pair of questions a ticker gets: the kind the profile names, or —
 * before it answers, or from an older server — a guess from the symbol alone.
 */
export function tickerFamily(
  asset: string | null | undefined,
  symbol: string,
  crypto = false,
): TickerFamily {
  if (asset === "crypto") return "coin";
  if (asset === "index") return "index";
  if (asset === "stock") return "stock";
  if (asset) return "fund";
  if (crypto || PAIR.test(symbol)) return "coin";
  if (symbol.startsWith("^")) return "index";
  return "stock";
}

/** How many suggestions the screen offers at most, whatever the page. */
const MAX_STARTERS = 5;

/** The suggestions for a page, its own first, then the general ones. */
export function startersFor(
  page: string,
  general: string[],
  own: readonly string[] = PAGE[page] ?? [],
): string[] {
  return [...own, ...general.filter((k) => !own.includes(k))].slice(0, MAX_STARTERS);
}

/** The conversations "pick up where you left off" offers: the latest two with something in them. */
export function recentThreads(threads: Conversation[], activeId: string | null) {
  return threads
    .filter((c) => c.id !== activeId && c.messages > 0 && !c.scheduled && !c.daily)
    .sort((a, b) => b.updated.localeCompare(a.updated))
    .slice(0, 2);
}

const FRESH = ["chat.starter_howto", "chat.starter_movers", "chat.starter_earnings"];

/** Analyse · research · import · alert. */
const CAPS = [
  ["chat.cap_analyze", CAP_PATHS[0]],
  ["chat.cap_web", CAP_PATHS[1]],
  ["chat.cap_import", CAP_PATHS[2]],
  ["chat.cap_alerts", CAP_PATHS[3]],
] as const;

type Book = {
  positions: { ticker: string; shares: number; weight?: number | null }[];
  /** The rows are the example book, not an import. */
  demo?: boolean;
};

/**
 * The position the rebalance suggestion names, and the weight it asks for:
 * the heaviest priced holding at half its weight, so the answer is a sale
 * with a tax to show. Unpriced rows have no weight, which also keeps out an
 * unlisted ISIN the question could not name.
 */
export function heaviest(positions: Book["positions"]): { top: string; n: number } {
  const priced = positions.filter((p) => p.shares && p.weight);
  const top = priced.reduce<(typeof priced)[number] | undefined>(
    (best, p) => (best && (best.weight ?? 0) >= (p.weight ?? 0) ? best : p),
    undefined,
  );
  if (!top) return { top: positions.find((p) => p.shares)?.ticker ?? "AAPL", n: 5 };
  return { top: top.ticker, n: Math.max(1, Math.round(((top.weight ?? 0) * 100) / 2)) };
}

export function Empty({
  onAsk,
  onLeave,
  threads = [],
  activeId = null,
  onOpen,
}: {
  onAsk: (question: string) => void;
  /** The listing, for "pick up where you left off". */
  threads?: Conversation[];
  activeId?: string | null;
  onOpen?: (cid: string) => void;
  /** Step aside for the page a row sends the reader to (a phone only). */
  onLeave: () => void;
}) {
  const t = useT();
  const { go, page, params } = useRoute();
  const account = useApi(async () => {
    const [book, watch] = await Promise.all([
      get("/portfolio/positions"),
      get("/watchlist"),
    ]);
    return {
      held: book.positions.filter((p) => p.shares).length,
      demo: Boolean(book.demo),
      heaviest: heaviest(book.positions),
      entries: watch.entries,
    };
  }, []);

  const loaded = account.state === "loaded" ? account.data : null;
  const held = loaded?.held ?? 0;
  const { top, n } = loaded?.heaviest ?? { top: "AAPL", n: 5 };
  // A failed read shows no number at all rather than a zero: "it reads your 0
  // positions" is a claim about the account, and this one was never counted.
  const intro =
    account.state !== "loaded"
      ? ""
      : held
        ? t("chat.empty_body", { n: held })
        : t("chat.empty_body_new", { n: loaded?.entries.length ?? 0 });
  const ticker = (params.get("ticker") ?? "").trim().toUpperCase();
  // A ticker page's questions name its ticker; without one they say nothing.
  const from = page === "ticker" && !ticker ? "" : page;
  // The kind of thing on screen decides which questions fit it. The ticker
  // page asked for the same profile, so this is the memo's answer.
  const profile = useApi(
    () =>
      from === "ticker"
        ? get<{ asset?: string | null; is_crypto?: boolean }>(
            `/ticker/${encodeURIComponent(ticker)}/profile`,
          )
        : Promise.resolve(null),
    [from, ticker],
  );
  const kind = profile.state === "loaded" ? profile.data : null;
  const own =
    from === "ticker"
      ? TICKER[tickerFamily(kind?.asset, ticker, Boolean(kind?.is_crypto))]
      : undefined;
  const shown = startersFor(from, held ? BOOK : FRESH, own);
  const counting = account.state === "loading" || profile.state === "loading";
  // The recent threads land with the questions above them, never before: how
  // many questions there are, and which take two lines, is only known then,
  // and a row about to be pressed must not move.
  const recent = onOpen && !counting ? recentThreads(threads, activeId) : [];
  // No import of the reader's own — none at all, or only the example book:
  // the chat works either way, but what it is best at is the reader's book,
  // so the first row asks for it. A failed read asks for nothing.
  const bare = loaded !== null && (held === 0 || loaded.demo);

  return (
    <div className="ag-chat-empty">
      <div className="ag-chat-empty-head">
        <span className="ag-chat-empty-title">
          {t(bare ? "chat.empty_title_new" : "chat.empty_title")}
        </span>
        {/* Its line is kept while the book is counted: what is under it does
            not move when the count lands. */}
        {account.state === "loading" ? (
          <span className="ag-chat-empty-body" aria-hidden="true">
            {"\u00a0"}
          </span>
        ) : (
          intro && <span className="ag-chat-empty-body">{intro}</span>
        )}
      </div>
      {bare ? (
        <button
          type="button"
          className="ag-chat-nudge"
          onClick={() => {
            go("import");
            if (phone()) onLeave();
          }}
        >
          <Icon name="upload_file" size={18} />
          <span>{t("chat.import_nudge")}</span>
          <Icon name="arrow_forward" size={16} />
        </button>
      ) : null}
      <div className="ag-chat-caps">
        {CAPS.map(([key, paths]) => (
          <div className="ag-chat-cap" key={key}>
            <CapGlyph paths={paths ?? ""} />
            <span>
              <Inline text={t(key)} />
            </span>
          </div>
        ))}
      </div>
      <div className="ag-chat-starters">
        <div className="ag-chat-group">{t("chat.start_with")}</div>
        {counting ? (
          <div className="ag-skeleton" aria-hidden="true">
            {BOOK.map((key) => (
              <div className="ag-skeleton-row" key={key} />
            ))}
          </div>
        ) : (
          <div className="ag-chat-rows-card">
            {shown.map((key) => {
              const prompt = t(key, { top, n, ticker });
              return (
                <button
                  type="button"
                  className="ag-chat-starter"
                  key={key}
                  onClick={() => onAsk(prompt)}
                >
                  <span>{prompt}</span>
                  <Glyph name="send" size={14} />
                </button>
              );
            })}
          </div>
        )}
      </div>
      {recent.length > 0 && onOpen ? (
        <div className="ag-chat-starters ag-chat-recent">
          <div className="ag-chat-group">{t("chat.recent")}</div>
          <div className="ag-chat-rows-card">
            {recent.map((c) => (
              <button
                type="button"
                className="ag-chat-starter"
                key={c.id}
                onClick={() => onOpen(c.id)}
              >
                <span>{(c.title || "").trim() || t("chat.untitled")}</span>
                <Glyph name="chevron_right" size={16} />
              </button>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
