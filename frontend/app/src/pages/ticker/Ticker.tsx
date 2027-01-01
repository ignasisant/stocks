/**
 * Ticker — one company, read top to bottom: what it costs, what the reader owns
 * of it, what it earns, what it is worth against its own history, how defensible
 * it looks, who inside it has been dealing, and who to compare it against.
 *
 * **The company is the URL.** `?ticker=AAPL` — the param every ticker cell in
 * this shell already links with — so a bookmark, a chat link or a notification
 * lands on the same stock. Written with `setParams`, which is what makes a
 * reload and a shared link agree.
 *
 * **Every block degrades on its own.** Fourteen routes back this page and any
 * of them is a throttled Yahoo pull away from nothing, so each gets its own
 * query and its own failure. A dead insider feed costs the insider card, not
 * the price chart above it.
 *
 * **The kind decides the page.** The search box finds shares, funds, coins and
 * indices alike, and a money-market fund read as a share is RSI calling cash
 * "overbought". The header names the kind with one line on what to read, and
 * `layout.ts` says which figures, averages and sections that kind gets.
 *
 * **No Plotly here.** This shell has no charting dependency and a page is not
 * free to add one. The charts are SVG built from design tokens — see
 * `plot.tsx`. There is no pan/box-select toolbar; there is every figure a
 * hover box needs, plus drag-to-zoom on the price chart.
 *
 * Deliberately absent, because the shell owns them: the chat drawer and the
 * guided tour, and with them the page's "Analyse with AI" button.
 */

import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { ReactionSection } from "./Reaction";
import { DividendSection } from "./Dividend";
import { DownsideSection } from "./Downside";
import { LevelsSection } from "./Levels";
import { NewsFeedSection } from "./NewsFeed";
import { ScenariosSection } from "./Scenarios";
import { TargetHistorySection } from "./TargetHistory";
import { AboutSection } from "./About";
import { AftermathSection } from "./Aftermath";
import { BigHoldersSection } from "./BigHolders";
import { HealthSection, MarginsSection, StockPaySection } from "./Statements";
import { type Query, useApi } from "../../shell/useApi";
import { useInView } from "../../shell/useInView";
import { Skeleton } from "../../shell/Layout";
import { useT } from "../../shell/i18n";
import { useCurrency } from "../../shell/session";
import { useRoute } from "../../shell/router";
import { Actions, type Mine } from "./Actions";
import { majorUnit, type TradeDefaults } from "./AddTrade";
import { AnalystsSection } from "./Analysts";
import { FinancialsChart, ValuationChart } from "./Charts";
import { DcfSection } from "./Dcf";
import { PeerBars, WorthSection } from "./Worth";
import {
  getAnalysts,
  getOptions,
  getReaction,
  getDividend,
  getAbout,
  getDownside,
  getLevels,
  getNewsFeed,
  getTargetHistory,
  getInsiderAftermath,
  getBigHolders,
  getMargins,
  getStockPay,
  getHealth,
  getBars,
  getComparables,
  getCrypto,
  getCryptoCycle,
  getCryptoHolding,
  getFundFit,
  getCryptoPositioning,
  getEvents,
  getFinancials,
  getFund,
  getInsiders,
  getShorts,
  getMetrics,
  getDcf,
  getMoat,
  getPeers,
  getPosition,
  heldPosition,
  getProfile,
  getQuote,
  getTrend,
  getValuation,
  getLastViewed,
  getWatchlist,
} from "./data";
import { CompareSection } from "./Compare";
import { PeerPicker } from "./Peers";
import { HoldingStrip, PriceSection, isRange, type Range } from "./Price";
import { SplitRepair } from "./Splits";
import { AssetStatsSection, KpiSourcesSection } from "./Reference";
import { CycleSection, HoldingSection, PositioningSection } from "./Crypto";
import { AiAsk } from "./AiAsk";
import {
  ComparablesSection,
  FundSection,
  InsidersSection,
  ShortsSection,
  MetricsSection,
  MoatSection,
} from "./Sections";
import { FundFitSection } from "./FundFit";
import { JudgedWait, ReadingSection, readingFigures } from "./Reading";
import { SectionTabs, sectionId, type SectionKey } from "./SectionTabs";
import { TransactionsSection } from "./Transactions";
import { DASH, percent } from "../../shell/format";
import { num } from "../../shell/numbers";
import { Card, Empty, FoldFigures, useMobile } from "./ui";
import { isBoolean, useKept } from "../../shell/viewMemory";
import type { Custodian, Profile, TickerPosition, WatchlistEntry } from "./types";
import "./ticker.css";
import { Badge } from "../../ui/Badge";
import { ASSETS, assetKind } from "../../shell/assets";
import { layout, resolveKind } from "./layout";

/**
 * The range every company opens on, whatever was picked on the last one: a
 * year reads the trend without a decade of history flattening it. A listing
 * younger than that is not offered "1Y" (`bars.ranges`) and shows "max".
 */
const OPENS: Range = "1y";
const noop = () => undefined;
const CANDLES_KEY = "ag-candles";

/**
 * Per-viewer conveniences only, and every one of them reads fine as a default.
 *
 * Storage can throw in a private window or with site data blocked, and it never
 * reaches another device — which is exactly why the company itself lives in the
 * URL and only the chart's shape lives here.
 */
function remembered(key: string, fallback: string): string {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function remember(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private window, blocked storage — the page works without it */
  }
}

export default function Page() {
  const t = useT();
  const head = useRef<HTMLElement>(null);
  const base = useCurrency();
  const mobile = useMobile();
  const { params, setParams } = useRoute();

  // `ticker` is the param every other page links with. `symbol` is accepted too
  // and never written: the API names the resolved symbol that way, and a link
  // built from a payload field should not be a dead end.
  const asked = (params.get("ticker") ?? params.get("symbol") ?? "")
    .trim()
    .toUpperCase();

  // Candles on a 390px screen are three pixels wide, so a phone defaults to the
  // line chart and a desktop to candles. `null` is "never chosen" — a reader who
  // picked once keeps their pick on both.
  const [candles, setCandles] = useState<boolean | null>(() => {
    const stored = remembered(CANDLES_KEY, "");
    return stored === "" ? null : stored === "1";
  });
  // Reset whenever the company changes. Each peer is a fundamentals pull, so
  // the rivals are filled in only once the comps card is on show, and never
  // over a list the reader has touched (`picksPeers`).
  const [peers, setPeers] = useState<string[]>([]);
  const [peersPicked, setPeersPicked] = useState(false);
  // The company whose rivals have been asked for and answered, found or not.
  const [rivalsFor, setRivalsFor] = useState<string | null>(null);
  useEffect(() => {
    setPeers([]);
    setPeersPicked(false);
  }, [asked]);
  const picksPeers = useCallback((next: string[]) => {
    setPeersPicked(true);
    setPeers(next);
  }, []);
  // The reader's alerts and rules here, as the header's actions read them,
  // for the line of their own marks under the price.
  const [mine, setMine] = useState<Mine | null>(null);

  const watchlist = useApi(() => getWatchlist(), []);
  // A write comes back with the whole row, so the star, the chips and the peer
  // picker read the answer rather than costing a second fetch of the list — and
  // a symbol that was only held or only searched for appears here the moment it
  // is starred, which is what makes that upsert visible.
  const [written, setWritten] = useState<WatchlistEntry[]>([]);
  const onEntry = useCallback((entry: WatchlistEntry) => {
    setWritten((all) => [
      ...all.filter((one) => one.ticker.toUpperCase() !== entry.ticker.toUpperCase()),
      entry,
    ]);
  }, []);
  const entries = useMemo(() => {
    const listed = watchlist.state === "loaded" ? watchlist.data.entries : [];
    const merged = new Map(listed.map((entry) => [entry.ticker.toUpperCase(), entry]));
    for (const entry of written) merged.set(entry.ticker.toUpperCase(), entry);
    return [...merged.values()];
  }, [watchlist, written]);

  // No company in the URL: the first favourite, then the rest of the watchlist.
  const fallback = useMemo(() => {
    const ordered = [
      ...entries.filter((entry) => entry.favorite),
      ...entries.filter((entry) => !entry.favorite),
    ];
    return ordered[0]?.ticker ?? null;
  }, [entries]);

  // The page is the last company the reader looked at; the watchlist's first
  // favourite is only for an account that has looked at none. undefined while
  // that is still being asked, so the fallback does not win the race.
  const [lastViewed, setLastViewed] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    if (asked) return;
    let live = true;
    getLastViewed()
      .then((last) => live && setLastViewed(last))
      .catch(() => live && setLastViewed(null));
    return () => {
      live = false;
    };
  }, [asked]);

  useEffect(() => {
    if (asked || lastViewed === undefined) return;
    const next = lastViewed ?? fallback;
    if (next) setParams({ ticker: next });
  }, [asked, lastViewed, fallback, setParams]);

  const ticker = asked || null;

  const onCandles = useCallback((next: boolean) => {
    setCandles(next);
    remember(CANDLES_KEY, next ? "1" : "0");
  }, []);

  // The header is what tells a reader the page landed on the company they asked
  // for, so it is its own query and the first one to answer.
  const profile = useApi(
    () => (ticker ? getProfile(ticker) : Promise.resolve<Profile | null>(null)),
    [ticker],
  );
  // Quote, calendar and holding do not depend on the range, so changing it
  // redraws the chart without re-fetching any of them.
  const quote = useApi(
    () => (ticker ? getQuote(ticker, base) : Promise.resolve(null)),
    [ticker, base],
  );
  const events = useApi(
    () => (ticker ? getEvents(ticker) : Promise.resolve(null)),
    [ticker],
  );
  const position = useApi(
    () =>
      ticker ? getPosition(ticker, base) : Promise.resolve<TickerPosition | null>(null),
    [ticker, base],
  );
  const fund = useApi(
    () => (ticker ? getFund(ticker, base) : Promise.resolve(null)),
    [ticker, base],
  );
  // Once per symbol, beside the quote: the range pills redraw the chart, not
  // the trend. A money-market or bond fund answers empty without a download.
  const trend = useApi(
    () => (ticker ? getTrend(ticker) : Promise.resolve(null)),
    [ticker],
  );

  // What kind of symbol this is decides what the page draws at all
  // (`layout.ts`). A coin gets its own cards and nothing below; a fund gets
  // its profile and nothing below; an index gets its chart and nothing below.
  // Everything under those — results, fundamentals, valuation, analysts, moat,
  // insiders, comps and the KPI sources — is a company's, and for the rest it
  // would be a column of empty cards that each cost a fetch.
  //
  // The kind is the profile's (`stocks.data.asset_kind`). A fund is also
  // whatever `/fund` says once it answers — a catalog fund Yahoo files as a
  // share must not get company cards; until then the profile's catalog guess
  // stands in, so a fund page does not flash them. A failed profile reads as a
  // company: the sections degrade on their own.
  const drawn = profile.state === "loaded" ? profile.data : null;
  // No such symbol: a typo through the search's "analyze" row, or a stale
  // link. The header says so and the page stops — fourteen cards each saying
  // "no data" is the same answer told badly, and every one of them a fetch.
  const absent = drawn?.found === false;
  const fundSays =
    fund.state === "loaded" ? Boolean(fund.data?.is_fund) : Boolean(drawn?.is_fund);
  const kind = resolveKind(assetKind(drawn?.asset), {
    crypto: Boolean(drawn?.is_crypto),
    fund: fundSays,
  });
  const shape = layout(kind);

  // A pick holds while the reader stays on the company; the next one opens on
  // `OPENS` again.
  const [picked, setPicked] = useState<{ ticker: string; range: Range } | null>(null);
  const chartRange: Range = picked && picked.ticker === ticker ? picked.range : OPENS;
  const onRange = useCallback(
    (next: Range) => {
      if (ticker) setPicked({ ticker, range: next });
    },
    [ticker],
  );
  // The ranges this company's history fills, as its last bars answered. Held
  // in state so the pills do not all come back while the next range loads,
  // and tagged with the company so the previous one's never apply here.
  const [fills, setFills] = useState<{ ticker: string; ranges: Range[] } | null>(null);
  // A new range keeps the old chart up until its bars land: swapping it for a
  // skeleton shrinks the page under a phone reader, whose scroll is clamped and
  // never comes back. Another company's chart is never the stand-in.
  const bars = useApi(
    () => (ticker ? getBars(ticker, chartRange) : Promise.resolve(null)),
    [ticker, chartRange],
    { keep: fills?.ticker === ticker },
  );
  useEffect(() => {
    if (bars.state !== "loaded" || !bars.data?.ranges?.length) return;
    setFills({ ticker: bars.data.ticker, ranges: bars.data.ranges.filter(isRange) });
  }, [bars]);
  const offered = fills && fills.ticker === ticker ? fills.ranges : null;
  // "1Y" on a listing half a year old is not re-fetched as "max": a year
  // trimmed from six months of history already IS the whole of it. Only the
  // pill and the period line change.
  const shown: Range = offered && !offered.includes(chartRange) ? "max" : chartRange;
  const crypto = shape.sections.stats;
  const company = profile.state !== "loading" && shape.sections.company && !absent;
  // Named once the profile has answered: a label that flips from "Share" to
  // "Money market" as the page loads is a wrong answer shown first.
  const named = drawn && !absent ? ASSETS[kind] : null;

  // The sections a reader could see so far on this company (`Slot`). The rest
  // are not asked for: on a phone they are folded headings, and on any screen
  // they are pages down — a dozen requests queued ahead of what the reader
  // went to next.
  const [seen, setSeen] = useState<{ ticker: string | null; ids: ReadonlySet<SlotId> }>(
    () => ({ ticker: null, ids: new Set() }),
  );
  const onSeen = useCallback(
    (id: SlotId) =>
      setSeen((prev) =>
        prev.ticker !== ticker
          ? { ticker, ids: new Set([id]) }
          : prev.ids.has(id)
            ? prev
            : { ticker, ids: new Set(prev.ids).add(id) },
      ),
    [ticker],
  );
  const wanted = (id: SlotId) => seen.ticker === ticker && seen.ids.has(id);
  // The read at the top asks for four cards' answers once the chart has had
  // its turn: it is the first thing on screen, but the price is what a reader
  // came for, and these are each a cold pull of their own.
  const reads = wanted("reading") && bars.state !== "loading";
  const wantsMetrics = wanted("fundamentals") || wanted("valuation") || reads;
  const wantsFinancials = wanted("results");
  const wantsDcf = wanted("dcf") || wanted("worth") || wanted("scenarios");
  const wantsMoat = wanted("moat") || reads;
  const wantsInsiders = wanted("insiders") || reads;
  const wantsShorts = wanted("shorts");
  const wantsReaction = wanted("reaction");
  const wantsMargins = wanted("margins");
  const wantsStockPay = wanted("stockpay");
  const wantsHealth = wanted("health");
  const wantsDividend = wanted("dividend");
  const wantsHolders = wanted("holders");
  const wantsAbout = wanted("about");
  const wantsDownside = wanted("downside");
  const wantsLevels = wanted("levels");
  const wantsTargets = wanted("targets");
  const wantsFeed = wanted("feed");
  const wantsAftermath = wanted("aftermath");
  const wantsAnalysts = wanted("analysts") || wanted("worth") || reads;
  const wantsCycle = wanted("cycle");
  const wantsPositioning = wanted("positioning");

  // `undefined` is "not asked yet" and `null` the server's "nothing": a slot
  // holds its heading on the first and gives way on the second (`settled`).
  const metrics = useApi(
    () =>
      ticker && company && wantsMetrics
        ? getMetrics(ticker, base)
        : Promise.resolve(undefined),
    [ticker, base, company, wantsMetrics],
  );
  const financials = useApi(
    () =>
      ticker && company && wantsFinancials
        ? getFinancials(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsFinancials],
  );
  const valuation = useApi(
    () => (ticker && company ? getValuation(ticker) : Promise.resolve(undefined)),
    [ticker, company],
  );
  const dcf = useApi(
    () => (ticker && company && wantsDcf ? getDcf(ticker) : Promise.resolve(undefined)),
    [ticker, company, wantsDcf],
  );
  const moat = useApi(
    () =>
      ticker && company && wantsMoat ? getMoat(ticker) : Promise.resolve(undefined),
    [ticker, company, wantsMoat],
  );
  const insiders = useApi(
    () =>
      ticker && company && wantsInsiders
        ? getInsiders(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsInsiders],
  );
  // Beside the insiders, not after them: its own request, painted when it lands.
  const shorts = useApi(
    () =>
      ticker && company && wantsShorts ? getShorts(ticker) : Promise.resolve(undefined),
    [ticker, company, wantsShorts],
  );
  const margins = useApi(
    () =>
      ticker && company && wantsMargins
        ? getMargins(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsMargins],
  );
  const stockPay = useApi(
    () =>
      ticker && company && wantsStockPay
        ? getStockPay(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsStockPay],
  );
  const health = useApi(
    () =>
      ticker && company && wantsHealth ? getHealth(ticker) : Promise.resolve(undefined),
    [ticker, company, wantsHealth],
  );
  const dividend = useApi(
    () =>
      ticker && company && wantsDividend
        ? getDividend(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsDividend],
  );
  const levels = useApi(
    () =>
      ticker && company && wantsLevels ? getLevels(ticker) : Promise.resolve(undefined),
    [ticker, company, wantsLevels],
  );
  const feed = useApi(
    () =>
      ticker && company && wantsFeed ? getNewsFeed(ticker) : Promise.resolve(undefined),
    [ticker, company, wantsFeed],
  );
  const targets = useApi(
    () =>
      ticker && company && wantsTargets
        ? getTargetHistory(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsTargets],
  );
  const downside = useApi(
    () =>
      ticker && company && wantsDownside
        ? getDownside(ticker, base)
        : Promise.resolve(undefined),
    [ticker, base, company, wantsDownside],
  );
  const about = useApi(
    () =>
      ticker && company && wantsAbout ? getAbout(ticker) : Promise.resolve(undefined),
    [ticker, company, wantsAbout],
  );
  const aftermath = useApi(
    () =>
      ticker && company && wantsAftermath
        ? getInsiderAftermath(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsAftermath],
  );
  const holders = useApi(
    () =>
      ticker && company && wantsHolders
        ? getBigHolders(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsHolders],
  );
  const reaction = useApi(
    () =>
      ticker && company && wantsReaction
        ? getReaction(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsReaction],
  );
  const analysts = useApi(
    () =>
      ticker && company && wantsAnalysts
        ? getAnalysts(ticker)
        : Promise.resolve(undefined),
    [ticker, company, wantsAnalysts],
  );

  // Its own request: cold it is a handful of option chains, and the card
  // draws without it.
  const wantsOptions = wanted("analysts");
  const options = useApi(
    () =>
      ticker && company && wantsOptions ? getOptions(ticker) : Promise.resolve(null),
    [ticker, company, wantsOptions],
  );

  const stats = useApi(
    () => (ticker && crypto ? getCrypto(ticker) : Promise.resolve(null)),
    [ticker, crypto],
  );
  const cycle = useApi(
    () =>
      ticker && shape.sections.cycle && wantsCycle
        ? getCryptoCycle(ticker)
        : Promise.resolve(undefined),
    [ticker, shape.sections.cycle, wantsCycle],
  );
  const positioning = useApi(
    () =>
      ticker && shape.sections.positioning && wantsPositioning
        ? getCryptoPositioning(ticker)
        : Promise.resolve(undefined),
    [ticker, shape.sections.positioning, wantsPositioning],
  );
  // Only for a coin the book holds: `/position` answers first, and a coin
  // nobody holds costs no replay.
  const holds = Boolean(
    shape.sections.holding && position.state === "loaded" && position.data?.held,
  );
  const coinHolding = useApi(
    () => (ticker && holds ? getCryptoHolding(ticker, base) : Promise.resolve(null)),
    [ticker, base, holds],
  );
  // A fund against the reader's book, but not for a cash fund whose basket is
  // deposits.
  const fits = Boolean(
    shape.sections.fundHoldings &&
    fund.state === "loaded" &&
    fund.data?.is_fund &&
    !fund.data.closed_end,
  );
  const fit = useApi(
    () => (ticker && fits ? getFundFit(ticker, base) : Promise.resolve(null)),
    [ticker, base, fits],
  );
  const coin = (drawn?.symbol || ticker || "").split("-")[0] ?? "";
  const comps = useApi(
    () =>
      ticker && peers.length
        ? getComparables([ticker, ...peers])
        : Promise.resolve(null),
    [ticker, peers.join(",")],
  );

  // The closest rivals, once the comps card is on show and while the reader
  // has not picked their own: an empty table asks a question the page can
  // answer. Three, so the one request stays a short one.
  const fillsPeers = Boolean(
    ticker && company && (wanted("comparables") || wanted("worth")) && !peersPicked,
  );
  useEffect(() => {
    if (!ticker || !fillsPeers) return;
    let live = true;
    getPeers(ticker)
      .then((body) => {
        if (!live) return;
        const rivals = body.related
          .filter((one) => one.source === "rival" && one.ticker !== ticker)
          .slice(0, AUTO_PEERS)
          .map((one) => one.ticker);
        setPeers((was) => (was.length ? was : rivals));
      })
      .catch(() => undefined)
      .finally(() => {
        if (live) setRivalsFor(ticker);
      });
    return () => {
      live = false;
    };
  }, [ticker, fillsPeers]);

  const held = useMemo(
    () => heldPosition(position.state === "loaded" ? position.data : null),
    [position],
  );
  // Whether this name was held the last time it loaded: the phone's holding
  // strip arrives with the position, above everything else, so a name that had
  // one keeps its room while the position is on its way.
  const [wasHeld, setWasHeld] = useKept(
    ticker ? `ticker.held.${ticker}` : null,
    false,
    isBoolean,
  );
  const positionLoaded = position.state === "loaded";
  const isHeld = Boolean(held?.held);
  useEffect(() => {
    if (positionLoaded) setWasHeld(isHeld);
  }, [positionLoaded, isHeld, setWasHeld]);
  // The holding's room, for a name that had one: its cards land above ones
  // already drawn, at the top of the page where nothing can scroll to make up
  // for it (`shell/keepPlace`).
  const holdsRoom = shape.holdable && wasHeld && position.state === "loading";
  // The reading's own room is a company's: a coin, a fund or an index that
  // was seen to be one does not open on a card that then goes away.
  const [wasCompany, setWasCompany] = useKept(
    ticker ? `ticker.company.${ticker}` : null,
    true,
    isBoolean,
  );
  const profileLoaded = profile.state === "loaded";
  useEffect(() => {
    if (profileLoaded) setWasCompany(company);
  }, [profileLoaded, company, setWasCompany]);
  // The same for the verdict under the reading: held unless this name had
  // none the last time, so an unrated one does not open on an empty gap.
  const [wasJudged, setWasJudged] = useKept(
    ticker ? `ticker.judged.${ticker}` : null,
    true,
    isBoolean,
  );
  const verdict = metrics.state === "loaded" ? metrics.data?.judged?.verdict : null;
  const metricsAnswered = metrics.state === "loaded" && metrics.data !== undefined;
  useEffect(() => {
    if (metricsAnswered) setWasJudged(Boolean(verdict) && verdict !== "unrated");
  }, [metricsAnswered, verdict, setWasJudged]);
  // The three ways to value it land one by one, each a row more: the card
  // waits for the last, so it is drawn once and not grown under the cards
  // below it. The rivals are two requests in a row and seconds when cold, so
  // they get a moment and no more: past it the card is drawn with what it has.
  const rivalsSettled =
    (peersPicked || rivalsFor === ticker) &&
    (peers.length === 0 ||
      (comps.state === "loaded" ? comps.data !== null : comps.state !== "loading"));
  const valued = settled(dcf) && settled(analysts);
  const [rivalsLate, setRivalsLate] = useState<string | null>(null);
  useEffect(() => {
    if (!valued || !ticker) return;
    const timer = window.setTimeout(() => setRivalsLate(ticker), RIVALS_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [valued, ticker]);
  const worthReady = valued && (rivalsSettled || rivalsLate === ticker);
  // Once drawn it stays drawn: rivals picked in the comparison reload its
  // third row, and the card is not swapped for its wait meanwhile.
  const [worthFor, setWorthFor] = useState<string | null>(null);
  useEffect(() => {
    if (worthReady && ticker) setWorthFor(ticker);
  }, [worthReady, ticker]);
  const worthShown = worthReady || worthFor === ticker;
  const entry =
    entries.find((one) => one.ticker.toUpperCase() === (ticker ?? "")) ?? null;
  // The grid's own P/E, for the valuation card's vintage warning: the two are
  // reconstructed from different feeds and legitimately diverge around earnings.
  const gridPe =
    metrics.state === "loaded"
      ? ((metrics.data?.kpis.find((kpi) => kpi.key === "pe_ttm")?.value as
          number | null) ?? null)
      : null;

  // For the read: `undefined` while a card's answer is still to come, `null`
  // when it failed and there is none to give.
  const loaded = <T,>(query: Query<T | undefined>): T | undefined | null =>
    query.state === "loaded"
      ? query.data
      : query.state === "loading"
        ? undefined
        : null;
  // A name the reader has bought or sold, open or closed: its rows are worth a
  // section. One they never traded costs no request.
  const ledgered = Boolean(
    shape.holdable && held && (held.held || held.trades.length > 0),
  );
  const sections = pageSections(t, {
    company,
    crypto,
    fund: Boolean(shape.sections.fund && fund.state === "loaded" && fund.data?.is_fund),
    compare: shape.compare,
    transactions: ledgered,
  });
  const live = quote.state === "loaded" ? quote.data : null;
  // The raw price, in the listing's unit: what the server's closes and the
  // reader's rule levels are in (pence stay pence here).
  const livePrice = live?.price ?? null;
  const liveHigh = live?.high_52w ?? null;
  const ruleQuote = useMemo(
    () => (livePrice === null ? null : { price: livePrice, high: liveHigh }),
    [livePrice, liveHigh],
  );
  // A typed trade opens in the holding's own currency when the book has one,
  // else the listing's (in its major unit: pence are never a ledger price),
  // else the account's. The live price only pre-fills a field in its currency.
  const quoted = majorUnit(live?.currency ?? null, live?.price ?? null);
  const tradeCurrency = held?.currency || quoted.currency || base;
  // 0 is a book that was read and holds none; null is one not read yet.
  const heldShares = held ? (held.held ? held.shares : 0) : null;
  const trade = useMemo<TradeDefaults | null>(
    () =>
      shape.holdable && !absent && tradeCurrency
        ? {
            currency: tradeCurrency,
            price: quoted.currency === tradeCurrency ? quoted.price : null,
            held: heldShares,
          }
        : null,
    [shape.holdable, absent, tradeCurrency, quoted.currency, quoted.price, heldShares],
  );
  const mini = (
    <>
      {drawn?.logo ? <img className="tk-logo" src={drawn.logo} alt="" /> : null}
      <b>{drawn?.symbol || ticker}</b>
      {live?.price != null ? (
        <span className="tk-tabs-price">{num(live.price, 2)}</span>
      ) : null}
      {live?.pct != null ? (
        <span className={live.pct >= 0 ? "ag-tone-up" : "ag-tone-down"}>
          {percent(live.pct, { digits: 1, signed: "always", tight: true }) ?? DASH}
        </span>
      ) : null}
    </>
  );

  // The figure each folded card wears under its title on a phone, out of the
  // answers the reading already holds: a card nobody opened asks for nothing.
  const figures = readingFigures(t, {
    trend: trend.state === "loaded" ? trend.data : null,
    valuation: valuation.state === "loaded" ? (valuation.data ?? null) : null,
    events: events.state === "loaded" ? (events.data?.earnings ?? []) : [],
    quote: live,
    moat: loaded(moat),
    analysts: loaded(analysts),
    insiders: loaded(insiders),
  });

  return (
    <FoldFigures.Provider value={figures}>
      <div className="tk-page">
        <header className="tk-header" ref={head}>
          <div className="tk-id">
            {drawn?.logo ? <img className="tk-logo" src={drawn.logo} alt="" /> : null}
            <div className="tk-names" data-wait={drawn ? undefined : ""}>
              <div className="tk-title">
                {/* The RESOLVED symbol. A ledger keeps whatever the broker wrote,
                  because that string is the audit trail — and "US81762P1021"
                  tells nobody it is ServiceNow. The URL and every link keep the
                  original. */}
                <h1>{drawn?.symbol || ticker || "—"}</h1>
                {drawn?.name &&
                drawn.name.toUpperCase() !== (drawn.symbol || "").toUpperCase() ? (
                  <span className="tk-name">{drawn.name}</span>
                ) : null}
              </div>
              {/* What this is, before whether the reader owns it: the search box
                finds shares, funds, coins and indices alike, and each is read
                by different figures. Then the reader's own: held, where, and
                the groups they filed it under. */}
              {named || held?.held || held?.custody?.length || entry?.tags.length ? (
                <div className="tk-meta">
                  {named ? <Badge>{t(named.label)}</Badge> : null}
                  {held?.held ? <Badge>{t("ticker.in_portfolio")}</Badge> : null}
                  <Custody marks={held?.custody ?? []} />
                  {entry?.tags.map((tag) => (
                    <span className="tk-group" key={tag}>
                      {tag}
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
          {/* One primary action, and the rest as icons beside it: the star is a
            state one press flips, so it stays in sight; alerts, tags, the
            journal and sharing are "More". */}
          {ticker && !absent ? (
            <div className="tk-acts">
              {/* The question is the kind's: a coin has no
                fundamentals, a fund no business of its own, and an index
                nothing to buy — so no button. A symbol still loading reads as
                a share: the prompt is a question, not a claim. */}
              {shape.ai ? (
                <AiAsk
                  ticker={ticker}
                  name={drawn?.name || ticker}
                  prompt={shape.ai}
                  angles={shape.kind === "stock"}
                />
              ) : null}
              <div className="tk-tools">
                <Actions
                  ticker={ticker}
                  name={drawn?.name ?? ""}
                  held={!!held?.held}
                  inBook={!!held && (held.held || held.trades.length > 0)}
                  onBookChanged={position.state === "loaded" ? position.reload : noop}
                  trade={trade}
                  entry={entry}
                  onEntry={onEntry}
                  onMine={setMine}
                  quote={ruleQuote}
                />
              </div>
            </div>
          ) : null}
          {/* No search box here: the shell's top-bar search is the one way to
            change company — two boxes that both navigate is one too many, and
            only the shell's keeps the recents. */}
        </header>

        {/* Nothing picked yet — an invitation rather than a column of empty
          cards. */}
        {!ticker ? (
          watchlist.state === "loading" ? (
            <Skeleton rows={6} />
          ) : (
            <Empty>{t("ticker.pick_prompt")}</Empty>
          )
        ) : absent ? (
          <Empty>{t("ticker.not_found", { ticker })}</Empty>
        ) : (
          <>
            {/* A phone's holder: the holding and any exit rule it has hit, before
              the index and the reading — the question they opened the page
              with. */}
            {mobile &&
            shape.holdable &&
            wasHeld &&
            (position.state === "loading" || quote.state === "loading") ? (
              <div className="ag-skeleton-row tk-hold-wait" aria-hidden="true" />
            ) : null}
            {mobile && shape.holdable ? (
              <HoldingStrip
                position={held}
                quote={live}
                units={shape.units}
                mine={mine}
                ticker={ticker}
              />
            ) : null}

            {/* The page's index, under the header and pinned once that scrolls
              away. Only for a page long enough to need one. */}
            <SectionTabs sections={sections} head={head} mini={mini} />

            {/* Before the figures it corrects: a missing split makes every one
              of them wrong, so the line that says so is read first. */}
            {shape.holdable ? (
              <SplitRepair
                ticker={ticker}
                position={held}
                onChanged={position.state === "loaded" ? position.reload : noop}
              />
            ) : null}

            {/* Until the profile says what this is, the room a company's tabs and
              reading will take is held: they arrive above the price card, and
              a card that was already drawn would be pushed down the page. */}
            {profile.state === "loading" && wasCompany ? (
              <ReadingWait judged={wasJudged} />
            ) : null}

            {/* A company's answers to the six questions, before any of the cards
              that hold them. */}
            {company ? (
              <Section at="summary" label={t("ticker.tab_summary")}>
                <Watch id="reading" onSeen={onSeen}>
                  {() => (
                    <ReadingSection
                      trend={trend.state === "loaded" ? trend.data : null}
                      valuation={
                        valuation.state === "loaded" ? (valuation.data ?? null) : null
                      }
                      events={
                        events.state === "loaded" ? (events.data?.earnings ?? []) : []
                      }
                      quote={live}
                      metrics={loaded(metrics)}
                      analysts={loaded(analysts)}
                      insiders={loaded(insiders)}
                      moat={loaded(moat)}
                      waiting={{
                        valuation: !settled(valuation),
                        trend: trend.state === "loading",
                        events: events.state === "loading",
                      }}
                      judgedRoom={wasJudged}
                    />
                  )}
                </Watch>
              </Section>
            ) : null}

            {/* The bars go down as a query: the price card keeps its range and
              chart controls through a failed fetch and shows the error in the
              chart's slot. */}
            <Section at="price" label={t("ticker.tab_price")}>
              <PriceSection
                query={bars}
                quote={live}
                events={events.state === "loaded" ? (events.data?.earnings ?? []) : []}
                position={held}
                range={shown}
                offered={offered}
                onRange={onRange}
                candles={candles ?? !mobile}
                onCandles={onCandles}
                shape={shape}
                fund={fund.state === "loaded" ? fund.data : null}
                stats={stats.state === "loaded" ? stats.data : null}
                cycle={events.state === "loaded" ? (events.data?.cycle ?? []) : []}
                valuation={
                  valuation.state === "loaded" ? (valuation.data ?? null) : null
                }
                trend={trend.state === "loaded" ? trend.data : null}
                ticker={ticker}
                mine={mine}
                positionRoom={holdsRoom}
              />
              <Slot
                key={`levels:${ticker}`}
                id="levels"
                title={t("ticker.levels_title")}
                ready={settled(levels)}
                onSeen={onSeen}
              >
                {levels.state === "loaded" && levels.data ? (
                  <LevelsSection data={levels.data} currency={live?.currency ?? null} />
                ) : null}
              </Slot>
              {held || holdsRoom ? (
                <Slot
                  key={`downside:${ticker}`}
                  id="downside"
                  title={t("ticker.downside_title")}
                  ready={settled(downside)}
                  onSeen={onSeen}
                >
                  {downside.state === "loaded" && downside.data ? (
                    <DownsideSection data={downside.data} />
                  ) : null}
                </Slot>
              ) : null}
            </Section>

            {/* A fund: its profile and how it sits with the reader's book. */}
            {shape.sections.fund && fund.state === "loaded" && fund.data?.is_fund ? (
              <Section at="fund" label={t("ticker.tab_fund")}>
                <FundSection fund={fund.data} holdings={shape.sections.fundHoldings} />
                {fit.state === "loaded" && fit.data ? (
                  <FundFitSection fund={fund.data} fit={fit.data} />
                ) : null}
              </Section>
            ) : null}

            {/* A coin pair: your coin first — the line no market source has —
              then where it sits in its cycle, then how the leveraged crowd
              holds it. No statements, no Form 4, no comps. */}
            {crypto ? (
              <Section at="market" label={t("ticker.tab_market")}>
                {coinHolding.state === "loaded" && coinHolding.data ? (
                  <HoldingSection holding={coinHolding.data} coin={coin} />
                ) : null}
                {shape.sections.cycle ? (
                  <Slot
                    key={`cycle:${ticker}`}
                    id="cycle"
                    title={t("ticker.cycle_title")}
                    ready={settled(cycle)}
                    onSeen={onSeen}
                  >
                    {cycle.state === "loaded" && cycle.data ? (
                      <CycleSection cycle={cycle.data} coin={coin} />
                    ) : null}
                  </Slot>
                ) : null}
                {shape.sections.positioning ? (
                  <Slot
                    key={`positioning:${ticker}`}
                    id="positioning"
                    title={t("ticker.positioning_title")}
                    ready={settled(positioning)}
                    onSeen={onSeen}
                  >
                    {positioning.state === "loaded" && positioning.data ? (
                      <PositioningSection data={positioning.data} coin={coin} />
                    ) : null}
                  </Slot>
                ) : null}
                {stats.state === "loaded" && stats.data ? (
                  <AssetStatsSection stats={stats.data} />
                ) : null}
              </Section>
            ) : null}

            {company ? (
              <>
                {/* What it is worth: the multiple against its own history, then
                  the cash it should make. */}
                <Section at="valuation" label={t("ticker.tab_valuation")}>
                  {/* The three ways to value it on one axis, then its multiples
                    against the rivals': the cards below hold the detail. */}
                  <Watch id="worth" onSeen={onSeen}>
                    {() =>
                      worthShown ? (
                        <>
                          <WorthSection
                            dcf={dcf.state === "loaded" ? dcf.data : null}
                            analysts={
                              analysts.state === "loaded" ? analysts.data : null
                            }
                            comps={comps.state === "loaded" ? comps.data : null}
                          />
                          <PeerBars
                            comps={comps.state === "loaded" ? comps.data : null}
                          />
                        </>
                      ) : (
                        <div className="tk-worth-wait">
                          <Card title={t("ticker.worth_title")}>
                            <Skeleton rows={4} />
                          </Card>
                        </div>
                      )
                    }
                  </Watch>
                  {/* Its figures are the price card's too, so they are already
                    here; the slot waits for the grid's P/E it is checked
                    against. */}
                  <Slot
                    key={`valuation:${ticker}`}
                    id="valuation"
                    title={t("ticker.valuation_history")}
                    ready={
                      wanted("valuation") && settled(metrics) && settled(valuation)
                    }
                    onSeen={onSeen}
                  >
                    {valuation.state === "loaded" && valuation.data ? (
                      <ValuationChart
                        data={valuation.data}
                        fundamentalPe={gridPe}
                        trades={held?.trades ?? []}
                      />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`dcf:${ticker}`}
                    id="dcf"
                    title={t("ticker.dcf")}
                    ready={settled(dcf)}
                    onSeen={onSeen}
                  >
                    {dcf.state === "loaded" && dcf.data ? (
                      <DcfSection dcf={dcf.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`scenarios:${ticker}`}
                    id="scenarios"
                    title={t("ticker.scenarios_title")}
                    ready={settled(dcf)}
                    onSeen={onSeen}
                  >
                    {dcf.state === "loaded" && dcf.data ? (
                      <ScenariosSection dcf={dcf.data} />
                    ) : null}
                  </Slot>
                </Section>

                {/* The business: annual results, the KPI grid, how defensible. */}
                <Section at="business" label={t("ticker.tab_business")}>
                  <Slot
                    key={`about:${ticker}`}
                    id="about"
                    title={t("ticker.about_title")}
                    ready={settled(about)}
                    onSeen={onSeen}
                  >
                    {about.state === "loaded" && about.data ? (
                      <AboutSection data={about.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`feed:${ticker}`}
                    id="feed"
                    title={t("ticker.feed_title")}
                    ready={settled(feed)}
                    onSeen={onSeen}
                  >
                    {feed.state === "loaded" && feed.data ? (
                      <NewsFeedSection data={feed.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`results:${ticker}`}
                    id="results"
                    title={t("ticker.chart_annual_title")}
                    ready={settled(financials)}
                    onSeen={onSeen}
                  >
                    {financials.state === "loaded" && financials.data ? (
                      <FinancialsChart data={financials.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`reaction:${ticker}`}
                    id="reaction"
                    title={t("ticker.reaction_title")}
                    ready={settled(reaction)}
                    onSeen={onSeen}
                  >
                    {reaction.state === "loaded" && reaction.data ? (
                      <ReactionSection data={reaction.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`margins:${ticker}`}
                    id="margins"
                    title={t("ticker.margins_title")}
                    ready={settled(margins)}
                    onSeen={onSeen}
                  >
                    {margins.state === "loaded" && margins.data ? (
                      <MarginsSection data={margins.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`stockpay:${ticker}`}
                    id="stockpay"
                    title={t("ticker.stockpay_title")}
                    ready={settled(stockPay)}
                    onSeen={onSeen}
                  >
                    {stockPay.state === "loaded" && stockPay.data ? (
                      <StockPaySection data={stockPay.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`health:${ticker}`}
                    id="health"
                    title={t("ticker.health_title")}
                    ready={settled(health)}
                    onSeen={onSeen}
                  >
                    {health.state === "loaded" && health.data ? (
                      <HealthSection data={health.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`dividend:${ticker}`}
                    id="dividend"
                    title={t("ticker.dividend_title")}
                    ready={settled(dividend)}
                    onSeen={onSeen}
                  >
                    {dividend.state === "loaded" && dividend.data ? (
                      <DividendSection data={dividend.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`fundamentals:${ticker}`}
                    id="fundamentals"
                    title={t("ticker.fundamentals")}
                    ready={settled(metrics)}
                    onSeen={onSeen}
                  >
                    {metrics.state === "loaded" && metrics.data ? (
                      <MetricsSection metrics={metrics.data} />
                    ) : null}
                  </Slot>

                  <Slot
                    key={`moat:${ticker}`}
                    id="moat"
                    title={t("ticker.moat")}
                    ready={settled(moat)}
                    onSeen={onSeen}
                  >
                    {moat.state === "loaded" && moat.data ? (
                      <MoatSection moat={moat.data} />
                    ) : null}
                  </Slot>
                </Section>

                {/* Who else has a view: the street, the insiders, the shorts.
                  Side by side where the page is wide enough
                  (`.tk-opinions`). */}
                <Section at="opinions" label={t("ticker.tab_opinions")}>
                  <div className="tk-opinions">
                    <Slot
                      key={`analysts:${ticker}`}
                      id="analysts"
                      title={t("ticker.analysts")}
                      ready={settled(analysts)}
                      onSeen={onSeen}
                    >
                      {analysts.state === "loaded" && analysts.data ? (
                        <AnalystsSection
                          data={analysts.data}
                          options={options.state === "loaded" ? options.data : null}
                        />
                      ) : null}
                    </Slot>

                    <Slot
                      key={`targets:${ticker}`}
                      id="targets"
                      title={t("ticker.targets_title")}
                      ready={settled(targets)}
                      onSeen={onSeen}
                    >
                      {targets.state === "loaded" && targets.data ? (
                        <TargetHistorySection
                          data={targets.data}
                          currency={live?.currency ?? null}
                        />
                      ) : null}
                    </Slot>

                    <Slot
                      key={`insiders:${ticker}`}
                      id="insiders"
                      title={t("ticker.insider_activity")}
                      ready={settled(insiders)}
                      onSeen={onSeen}
                    >
                      {insiders.state === "loaded" && insiders.data ? (
                        <InsidersSection insiders={insiders.data} />
                      ) : null}
                    </Slot>

                    <Slot
                      key={`aftermath:${ticker}`}
                      id="aftermath"
                      title={t("ticker.aftermath_title")}
                      ready={settled(aftermath)}
                      onSeen={onSeen}
                    >
                      {aftermath.state === "loaded" && aftermath.data ? (
                        <AftermathSection data={aftermath.data} />
                      ) : null}
                    </Slot>

                    <Slot
                      key={`holders:${ticker}`}
                      id="holders"
                      title={t("ticker.holders_title")}
                      ready={settled(holders)}
                      onSeen={onSeen}
                    >
                      {holders.state === "loaded" && holders.data ? (
                        <BigHoldersSection data={holders.data} />
                      ) : null}
                    </Slot>

                    <Slot
                      key={`shorts:${ticker}`}
                      id="shorts"
                      title={t("ticker.shorts_title")}
                      ready={settled(shorts)}
                      onSeen={onSeen}
                    >
                      {shorts.state === "loaded" && shorts.data ? (
                        <ShortsSection shorts={shorts.data} />
                      ) : null}
                    </Slot>
                  </div>
                </Section>
              </>
            ) : null}

            {/* "Did it beat the index" closes the read, whatever the kind; a
              company's rivals table goes with it. Not before the profile
              answers: alone under the price card it would count as seen, and
              be asked for before the sections that then come in above it. */}
            {company || (shape.compare && profile.state !== "loading") ? (
              <Section at="compare" label={t("ticker.tab_compare")}>
                {shape.compare ? (
                  <Slot
                    key={`compare:${ticker}`}
                    id="compare"
                    title={t("ticker.compare")}
                    note={t("ticker.compare_note", { base })}
                    ready={wanted("compare")}
                    onSeen={onSeen}
                  >
                    <CompareSection ticker={ticker} base={base} />
                  </Slot>
                ) : null}
                {company ? (
                  <Watch
                    key={`comparables:${ticker}`}
                    id="comparables"
                    onSeen={onSeen}
                    folds
                  >
                    {(onShown) => (
                      <ComparablesSection
                        comps={comps.state === "loaded" ? comps.data : null}
                        onShown={onShown}
                      >
                        <PeerPicker
                          ticker={ticker}
                          watchlist={entries}
                          peers={peers}
                          onPeers={picksPeers}
                        />
                      </ComparablesSection>
                    )}
                  </Watch>
                ) : null}
                {company ? <KpiSourcesSection /> : null}
              </Section>
            ) : null}

            {/* The reader's own rows, last: a record to check against a
              statement now and then, not something read on every visit. */}
            {ledgered && held && ticker ? (
              <Section at="transactions" label={t("ticker.tab_transactions")}>
                <TransactionsSection
                  ticker={ticker}
                  base={base}
                  position={held}
                  units={shape.units}
                  last={quoted}
                />
              </Section>
            ) : null}
          </>
        )}
      </div>
    </FoldFigures.Provider>
  );
}

/** Rivals filled in for a company whose reader has not picked their own. */
const AUTO_PEERS = 3;

/** How long "what is it worth" waits for the rivals' row before it is drawn without it. */
const RIVALS_WAIT_MS = 1200;

/**
 * The page's sections in reading order, for the strip of tabs: only the ones
 * this kind of asset draws.
 */
function pageSections(
  t: ReturnType<typeof useT>,
  has: {
    company: boolean;
    crypto: boolean;
    fund: boolean;
    compare: boolean;
    transactions: boolean;
  },
): { key: SectionKey; label: string }[] {
  // The reader's own rows close the page: a record checked against a
  // statement now and then, not read on every visit.
  const mine: SectionKey[] = has.transactions ? ["transactions"] : [];
  const keys: SectionKey[] = has.company
    ? ["summary", "price", "valuation", "business", "opinions", "compare", ...mine]
    : [
        "price",
        ...(has.fund ? (["fund"] as const) : []),
        ...(has.crypto ? (["market"] as const) : []),
        ...(has.compare ? (["compare"] as const) : []),
        ...mine,
      ];
  return keys.map((key) => ({ key, label: t(`ticker.tab_${key}`) }));
}

/** One of the page's sections: the place a tab jumps to. */
/**
 * The tab strip and the reading's tiles as empty shapes the size they take
 * once drawn, so the page below them stays where it is when they arrive.
 */
function ReadingWait({ judged }: { judged: boolean }) {
  const t = useT();
  return (
    <>
      <div className="tk-tabs-wait" aria-hidden="true">
        {Array.from({ length: 4 }, (_, index) => (
          <span className="ag-skeleton-row" key={index} />
        ))}
      </div>
      <section className="tk-sec" aria-hidden="true">
        <Card title={t("ticker.reading")}>
          <ul className="tk-signals">
            {Array.from({ length: 6 }, (_, index) => (
              <li key={index}>
                <span className="ag-kpi-link tk-signal-wait">
                  <span className="ag-skeleton-row" />
                </span>
              </li>
            ))}
          </ul>
          {judged ? <JudgedWait /> : null}
        </Card>
      </section>
    </>
  );
}

function Section({
  at,
  label,
  children,
}: {
  at: SectionKey;
  label: string;
  children: ReactNode;
}) {
  return (
    <section id={sectionId(at)} className="tk-sec" aria-label={label}>
      {children}
    </section>
  );
}

/**
 * A part of the page drawn at once but marked seen (`onSeen`) only once it is
 * near the viewport — and, with `folds`, once its card is on show, which the
 * card reports through the callback it is handed.
 */
function Watch({
  id,
  onSeen,
  folds = false,
  children,
}: {
  id: SlotId;
  onSeen: (id: SlotId) => void;
  folds?: boolean;
  children: (onShown: () => void) => ReactNode;
}) {
  const [ref, near] = useInView<HTMLDivElement>();
  const [shown, setShown] = useState(!folds);
  const show = useCallback(() => setShown(true), []);
  useEffect(() => {
    if (near && shown) onSeen(id);
  }, [near, shown, id, onSeen]);
  return (
    <div ref={ref} className="tk-slot">
      {children(show)}
    </div>
  );
}

/** The sections below the price that wait to be seen; each is its card's fold id. */
type SlotId =
  | "reading"
  | "worth"
  | "comparables"
  | "results"
  | "fundamentals"
  | "valuation"
  | "dcf"
  | "scenarios"
  | "analysts"
  | "moat"
  | "insiders"
  | "shorts"
  | "reaction"
  | "margins"
  | "stockpay"
  | "health"
  | "dividend"
  | "holders"
  | "about"
  | "downside"
  | "levels"
  | "targets"
  | "feed"
  | "aftermath"
  | "compare"
  | "cycle"
  | "positioning";

/** Answered or failed — not a query still waiting to be asked or to answer. */
function settled(query: Query<unknown>): boolean {
  return query.state === "loaded"
    ? query.data !== undefined
    : query.state !== "loading";
}

/**
 * A section below the price, asked for once a reader could see it: near the
 * viewport (`useInView`, which also waits while a phone's assistant covers the
 * page) and on show — on a phone the cards fold to their headings, and a
 * folded one shows nothing to fetch for.
 *
 * Until it is `ready` it holds its own card, folded under the same id and
 * heading, so a phone's index of headings is there from the start and the
 * section opens where the reader opened it.
 */
function Slot({
  id,
  title,
  note,
  ready,
  onSeen,
  children,
}: {
  id: SlotId;
  title: string;
  note?: string;
  ready: boolean;
  onSeen: (id: SlotId) => void;
  children: ReactNode;
}) {
  const [ref, near] = useInView<HTMLDivElement>();
  const [shown, setShown] = useState(false);
  const show = useCallback(() => setShown(true), []);
  useEffect(() => {
    if (near && shown) onSeen(id);
  }, [near, shown, id, onSeen]);
  return (
    <div ref={ref} className="tk-slot">
      {ready ? (
        children
      ) : (
        <Card fold={id} title={title} note={note} onShown={show}>
          <Skeleton rows={4} />
        </Card>
      )}
    </div>
  );
}

/**
 * Whose account the shares sit in: one brand mark per custodian, with its share
 * of the position on the tooltip.
 *
 * The two buckets that are not brands — a hand-entered row, and shares no
 * import note attributes — carry no logo and no name, because theirs is a
 * translated string. They read as a name pill rather than as a gap.
 */
function Custody({ marks }: { marks: Custodian[] }) {
  const t = useT();
  if (marks.length === 0) return null;
  return (
    <span className="tk-custody">
      {marks.map((mark) => {
        const name = mark.name || t(`portfolio.broker_${mark.broker}`);
        // The share only says something when there is more than one holder.
        const title =
          marks.length > 1 ? `${name} · ${Math.round(mark.share * 100)}%` : name;
        return mark.logo ? (
          <img
            className="tk-custody-mark"
            key={mark.broker}
            src={mark.logo}
            alt={title}
            title={title}
          />
        ) : (
          <Badge key={mark.broker} title={title}>
            {name}
          </Badge>
        );
      })}
    </span>
  );
}
