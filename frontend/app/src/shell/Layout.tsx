/**
 * The chrome every page sits in: the nav rail, and the states a page can be in
 * before it has anything to show.
 *
 * The four states are the shell's job and not each page's. A page that hand-
 * rolls its own is a page that will eventually render a spinner forever, or a
 * zero where a number could not be fetched — which is the failure this whole
 * API was built to make impossible.
 */

import {
  createContext,
  lazy,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
// The mark the landing and the favicon already draw (`web/assets/`),
// imported rather than copied into this app: two files would be one logo only
// until somebody changed one of them. Vite hashes it into the build and emits
// it beside the bundle; `vite.config.ts` grants the dev server the read.
import logoUrl from "../../../../src/stocks/web/assets/mybrainstock-icon.svg?url";
import logoLightUrl from "../../../../src/stocks/web/assets/mybrainstock-icon-light.svg?url";
import { Drawer } from "../chat/Drawer";
import type { Claim } from "../api.gen";
import { shippedLang, useLang, useT } from "./i18n";
import { useKeptPlace } from "./keepPlace";
import { Feedback } from "./Feedback";
import { openAssistant, useAssistantUnread, useAssistantWorking } from "./assistant";
import { usePhone } from "./phone";
import { Search, focusSearch } from "./Search";
import { FeedbackReply } from "./FeedbackReply";
import { InstallNudge } from "./InstallNudge";
import { PageTip } from "./PageTip";
import { PageTour } from "./PageTour";
import { ASSISTANT, guideStop, onGuideStop } from "./tourPark";
import { Link, depth, useRoute } from "./router";
import { BOTTOM, PAGES, sections } from "./pages";
import "./shell.css";
import { ApiError, isTransient } from "./api";
import { AmountsToggle } from "./AmountsToggle";
import { useTickerHold } from "./tickerHold";
import { Icon } from "./Icon";
import { SignIn } from "./signin";
import { useBank, useSession } from "./session";
import { BringBar } from "./Bring";
import { LITE, LITE_BOTTOM } from "./start";
import type { Query } from "./useApi";
import { ActivityBanner, Skeleton, StaleNotice, WaitingFor } from "./Loading";
import { AmbientLight } from "./ambient";
import { NumPad } from "../ui/NumPad";
import { Toaster } from "../ui/Toaster";
import { usePresence, useSwipeDismiss } from "./useSheet";
import { PullRefresh } from "./PullRefresh";
import { useDeviceClaim, useWorkerOpen } from "./push";
import { useReloadOnReturn } from "./resume";
import { isTextField } from "./viewport";
import { useZoneSync } from "./zone";
import { useResolvedTheme } from "./themeMode";

// Mounted on every page, shown to almost nobody on any one visit: the tour
// and what's-new modal (with Welcome, ~24 KB) and two once-in-a-while
// prompts. Split out of the entry bundle so the first paint does not parse
// them (PERF-09); each decides for itself, after its chunk lands, whether
// there is anything to show.
const heldMenu = () => import("./TickerMenu");
const TickerMenu = lazy(heldMenu);
const Tour = lazy(() => import("./Tour").then((m) => ({ default: m.Tour })));
const ProfilePrompt = lazy(() =>
  import("./ProfilePrompt").then((m) => ({ default: m.ProfilePrompt })),
);
const RatePrompt = lazy(() =>
  import("./RatePrompt").then((m) => ({ default: m.RatePrompt })),
);

/**
 * Whether the rail is folded to its icons, remembered per browser.
 *
 * Browser storage rather than `/prefs`: which one of two chromes a screen
 * shows is a property of the screen, not of the account — the same book read
 * on a laptop beside an editor and on a wide monitor wants different answers,
 * and a preference would make the second one overwrite the first. Read once,
 * synchronously, so the rail never paints open and then folds.
 */
const FOLDED = "navFolded";

function storedFold(): boolean {
  try {
    return window.localStorage.getItem(FOLDED) === "1";
  } catch {
    // Private windows and blocked site data throw on the read itself. An
    // unfolded rail is the right thing to show when nobody can say otherwise.
    return false;
  }
}

/** How long the peeked rail takes to fold away — the `.ag-nav` clip-path
 *  transition under `[data-nav="peek-out"]` in styles.css. */
const PEEK_OUT_MS = 160;

/**
 * Back, for an app opened from a home screen: standalone, there is no browser
 * toolbar and so no back button, and iOS has no system one either — a reader
 * who tapped through to a ticker had no way to the list they came from. Only
 * once this visit has gone somewhere (`depth`), so it never walks out of the
 * app; hidden by the stylesheet everywhere but standalone.
 */
function Back() {
  const t = useT();
  useRoute(); // re-read `depth` on every navigation
  if (depth() === 0) return null;
  return (
    <button type="button" className="ag-back" onClick={() => window.history.back()}>
      <Icon name="arrow_back" />
      <span>{t("nav.back")}</span>
    </button>
  );
}

function Nav() {
  const theme = useResolvedTheme();
  const working = useAssistantWorking();
  const unread = useAssistantUnread();
  const t = useT();
  const { page } = useRoute();
  // The section guide's current stop (`Tour`): its entry is ringed, so the
  // reader learns where the section lives and not only what it does. On the
  // phone bar an entry kept in the sheet rings "More" instead.
  const guide = useSyncExternalStore(onGuideStop, guideStop);
  // Somebody who does not invest yet has the pages that need no book.
  const lite = useSession().prefs.start === "lite";
  const bottom = lite ? LITE_BOTTOM : BOTTOM;
  const guideInSheet = guide !== null && guide !== ASSISTANT && !bottom.includes(guide);
  const [folded, setFolded] = useState(storedFold);
  // On a desktop the search field lives in the rail, under the brand; on a
  // phone the rail is the bottom bar and the field stays above the page.
  const phone = usePhone();
  // The phone bar's "More" sheet. Closed by any move, so it never outlives the
  // page it was opened over.
  const [more, setMore] = useState(false);
  useEffect(() => setMore(false), [page]);
  // Escape closes it, and hands focus back to the button that opened it so a
  // keyboard reader is not left on a link that has just left the tree.
  const moreButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!more) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setMore(false);
      moreButton.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [more]);
  // A soft keyboard covers the lower half of a phone; a tab bar riding above
  // it would leave a sliver of page. Hidden for as long as a text field holds
  // focus (`:root[data-kbd]`, shell.css) — only on touch, where there is one.
  useEffect(() => {
    const set = (on: boolean) => {
      if (on && !window.matchMedia?.("(pointer: coarse)").matches) return;
      if (on) document.documentElement.dataset.kbd = "";
      else delete document.documentElement.dataset.kbd;
    };
    const onIn = (event: FocusEvent) => set(isTextField(event.target));
    const onOut = () => set(false);
    document.addEventListener("focusin", onIn);
    document.addEventListener("focusout", onOut);
    return () => {
      document.removeEventListener("focusin", onIn);
      document.removeEventListener("focusout", onOut);
      delete document.documentElement.dataset.kbd;
    };
  }, []);
  // It drops back behind the bar rather than vanishing, and a finger can pull
  // it down.
  const sheet = useRef<HTMLDivElement>(null);
  const morePresence = usePresence(more);
  useSwipeDismiss(sheet, "y", () => setMore(false), { enabled: morePresence.mounted });

  // Folded, a pointer resting on the rail unfolds it over the page — labels and
  // all — and leaving folds it back. Over, not beside: the grid column keeps
  // its icon width, so the page never reflows under a cursor that was only
  // passing through. The fold control is what makes it stay.
  // "out" is the fold back: the rail keeps its open width while the reveal
  // runs in reverse (`PEEK_OUT_MS`, styles.css), then drops to the column.
  const [peek, setPeek] = useState<"off" | "on" | "out">("off");
  // A rail folded by its own button is still under the pointer that pressed
  // it; peeking straight back open would make the press look ignored. Held off
  // until the pointer leaves.
  const held = useRef(false);
  const timer = useRef<number | undefined>(undefined);
  const peekRef = useRef(peek);
  peekRef.current = peek;
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const fold = useCallback((next: boolean) => {
    setFolded(next);
    window.clearTimeout(timer.current);
    setPeek("off");
    held.current = next;
    try {
      window.localStorage.setItem(FOLDED, next ? "1" : "0");
    } catch {
      // The rail has already moved; a preference that could not be written is
      // worth exactly one lost reload.
    }
  }, []);

  const enter = useCallback(() => {
    // Touch screens fire a synthetic enter on every tap; only a real hover
    // pointer peeks. The phone bar never does either way (see styles.css).
    if (held.current || !window.matchMedia?.("(hover: hover)").matches) return;
    window.clearTimeout(timer.current);
    // Back in while it is still folding away: reopen from where it is (the
    // transition retargets) rather than waiting out the delay again.
    if (peekRef.current === "out") return setPeek("on");
    // A beat before opening, so a cursor crossing to the page's left edge
    // does not flash the rail open on its way past.
    timer.current = window.setTimeout(() => setPeek("on"), 120);
  }, []);

  const leave = useCallback(() => {
    held.current = false;
    window.clearTimeout(timer.current);
    // Reduced motion has no fold-away to wait out (styles.css drops it).
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (peekRef.current !== "on" || still) return setPeek("off");
    setPeek("out");
    timer.current = window.setTimeout(() => setPeek("off"), PEEK_OUT_MS);
  }, []);

  // The rail's width is the shell's grid column, not the rail's own property,
  // so the state has to reach an ancestor. The document element rather than a
  // class on `.ag-shell`, which `Layout` renders and this component does not.
  // "peek" keeps the folded column and draws the open rail over it.
  useEffect(() => {
    document.documentElement.dataset.nav = !folded
      ? "open"
      : peek === "on"
        ? "peek"
        : peek === "out"
          ? "peek-out"
          : "folded";
  }, [folded, peek]);

  const label = t(folded ? "nav.expand" : "nav.collapse");
  // Grouped under the menu's headers (`stocks.navigation.sections`): Home on
  // its own, then Portfolio, Market and Account. Bank joins the Account group
  // only for a reader `/me` says is on its allowlist — for everyone else the
  // page stays reachable by URL and absent from the rail.
  const bank = useBank();
  const groups = lite
    ? sections(PAGES.filter((entry) => LITE.includes(entry.slug)))
    : sections(PAGES, bank ? ["bank"] : []);
  return (
    <nav
      className="ag-nav"
      aria-label={t("nav.sections")}
      onMouseEnter={folded ? enter : undefined}
      onMouseLeave={folded ? leave : undefined}
    >
      {/* The brand, and the control that folds the rail under it. Neither
          belongs on a phone, where the rail is the bottom tab bar and the
          page header already carries the mark — `ag-nav-brand` is hidden
          below 640px, as the labels are. */}
      <div className="ag-nav-brand">
        {/* The mark's ink half is white: on the light theme it takes its
            dark-ink twin, or half the bull disappears into the page. */}
        <img
          className="ag-nav-mark"
          src={theme === "light" ? logoLightUrl : logoUrl}
          alt=""
          width={24}
          height={24}
        />
        <span className="ag-nav-wordmark">MyBrainStock</span>
        <button
          type="button"
          className="ag-nav-fold"
          onClick={() => fold(!folded)}
          title={label}
          aria-label={label}
          aria-expanded={!folded}
        >
          <Icon name="side_panel" />
        </button>
      </div>
      {phone ? null : <Search />}
      {groups.map((group) => (
        <div className="ag-nav-group" key={group.section ?? "top"}>
          {group.section ? (
            // A header, not a link: it names the group for a reader scanning
            // the rail, and it is hidden where there is no room for words
            // (folded, and on the phone bar).
            <span className="ag-nav-section">{t(group.section)}</span>
          ) : null}
          {group.pages.map((entry) => (
            <Link
              key={entry.slug}
              page={entry.slug}
              current={entry.slug === page}
              className={[
                "ag-nav-item",
                entry.slug === page ? "ag-nav-on" : "",
                entry.slug === guide ? "ag-nav-guide" : "",
                bottom.includes(entry.slug) ? "" : "ag-nav-extra",
              ]
                .filter(Boolean)
                .join(" ")}
              // Folded, the glyph is all there is: without this the rail
              // becomes nine unnamed icons for a pointer as well as a reader.
              title={folded && peek === "off" ? t(entry.label) : undefined}
              // The name a reader hears wherever the label is hidden: the
              // folded rail, and a peek before the labels arrive.
              label={t(entry.label)}
            >
              <Icon name={entry.icon} />
              <span className="ag-nav-label">{t(entry.label)}</span>
            </Link>
          ))}
        </div>
      ))}
      {/* Foot of the rail: reachable from every page, in the way of none of
          them. On a phone it moves into the "More" sheet. */}
      <div className="ag-nav-foot">
        {lite ? null : <AmountsToggle rail />}
        <Feedback />
      </div>
      {/* Phones only: the assistant is a destination of the bar rather than a
          floating button over the page (`.ag-chat-fab` is hidden there).
          Pressed while the drawer is open it lights up from the root's
          `data-chat` mark, since the drawer is not this component's state. */}
      <button
        type="button"
        className={
          guide === ASSISTANT
            ? "ag-nav-item ag-nav-ask ag-nav-guide"
            : "ag-nav-item ag-nav-ask"
        }
        data-busy={working || undefined}
        aria-busy={working || undefined}
        onClick={() => openAssistant()}
      >
        <Icon name="chat_bubble" />
        {unread ? <span className="ag-nav-ask-dot" aria-hidden="true" /> : null}
        <span className="ag-nav-label">{t("chat.title")}</span>
        {working ? <span className="ag-sr">{t("chat.tab_working")}</span> : null}
        {unread ? <span className="ag-sr">{t("chat.tab_unread")}</span> : null}
      </button>
      {/* Phones only: the bar holds `BOTTOM`, and this is the way to the rest
          — the drawer the DS spec keeps behind the bar. */}
      <button
        type="button"
        className={[
          "ag-nav-item ag-nav-more",
          more ? "ag-nav-on" : "",
          guideInSheet ? "ag-nav-guide" : "",
        ]
          .filter(Boolean)
          .join(" ")}
        ref={moreButton}
        onClick={() => setMore(!more)}
        aria-expanded={more}
        aria-controls="ag-nav-sheet"
        aria-label={t("nav.more")}
      >
        <Icon name="more_horiz" />
        <span className="ag-nav-label">{t("nav.more")}</span>
      </button>
      {morePresence.mounted ? (
        <>
          <div
            className="ag-nav-scrim"
            role="presentation"
            onClick={() => setMore(false)}
          />
          <div
            ref={sheet}
            id="ag-nav-sheet"
            className="ag-nav-sheet"
            data-leaving={morePresence.leaving ? "" : undefined}
          >
            {groups.map((group) => {
              const extra = group.pages.filter((entry) => !bottom.includes(entry.slug));
              if (!extra.length) return null;
              return (
                <div className="ag-nav-group" key={group.section ?? "top"}>
                  {group.section ? (
                    <span className="ag-nav-section">{t(group.section)}</span>
                  ) : null}
                  {extra.map((entry) => (
                    <Link
                      key={entry.slug}
                      page={entry.slug}
                      current={entry.slug === page}
                      className={[
                        "ag-nav-item",
                        entry.slug === page ? "ag-nav-on" : "",
                        entry.slug === guide ? "ag-nav-guide" : "",
                      ]
                        .filter(Boolean)
                        .join(" ")}
                    >
                      <Icon name={entry.icon} />
                      <span>{t(entry.label)}</span>
                    </Link>
                  ))}
                </div>
              );
            })}
            <Feedback />
          </div>
        </>
      ) : null}
    </nav>
  );
}

export { Skeleton };

/** The page column, which the skip link and every navigation move focus to. */
export const MAIN_ID = "ag-main";

/**
 * First stop for a keyboard: jumps past the rail to the page. A real anchor
 * would push a history entry (and `popstate`), which the router would read as
 * a step; so it focuses the column itself.
 */
export function SkipLink() {
  const t = useT();
  return (
    <a
      className="ag-skip"
      href={`#${MAIN_ID}`}
      onClick={(event) => {
        event.preventDefault();
        document.getElementById(MAIN_ID)?.focus();
      }}
    >
      {t("nav.skip")}
    </a>
  );
}

/** The right end of the search row, where a page puts its own top action. */
const TopSlot = createContext<HTMLElement | null>(null);

/**
 * A page's action on the search row, level with the top bar's field rather
 * than on a row of its own under it: the row's right side is empty on every
 * page anyway. Renders nothing until the slot has mounted.
 */
export function TopActions({ children }: { children: ReactNode }) {
  const slot = useContext(TopSlot);
  return slot ? createPortal(children, slot) : null;
}

/** What this device tells the account, and hears from it, whatever is drawn. */
export function useDevice(): void {
  // A Home Screen app lives in the background for hours: coming back to it
  // asks for today's figures, and so does its own pull (`shell/resume`).
  useReloadOnReturn();
  useWorkerOpen();
  const lang = useLang();
  useDeviceClaim(shippedLang(lang) as Claim["lang"]);
  useZoneSync();
}

/** The menu of the ticker being held, once there has been one. */
function HeldTicker() {
  const [ticker, setTicker] = useState<string | null>(null);
  useTickerHold(setTicker, () => void heldMenu().catch(() => undefined));
  return ticker ? (
    <Suspense fallback={null}>
      <TickerMenu ticker={ticker} onClose={() => setTicker(null)} />
    </Suspense>
  ) : null;
}

export function Layout({ children }: { children: ReactNode }) {
  // While the next screen's code is still arriving the one on screen stays
  // (`useRoute` moves in a transition); the column says so, and dims once the
  // wait is long enough to notice (`styles.css`).
  const { pending, page, params, setParams } = useRoute();
  const lite = useSession().prefs.start === "lite";
  const phone = usePhone();
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  // What the reader is on stays where it is while the page around it loads.
  const main = useRef<HTMLElement>(null);
  useKeptPlace(main);
  useDevice();
  // `?find=1` — the app icon's "Search" shortcut (`manifest.webmanifest`): the
  // field is focused once and the parameter comes off the address.
  const find = params.get("find");
  useEffect(() => {
    if (!find) return;
    setParams({ find: undefined });
    focusSearch();
  }, [find, setParams]);
  return (
    <div className="ag-shell">
      <SkipLink />
      {/* The brand light behind everything (`shell/ambient`); `?ambient=0`
          turns it off. */}
      <AmbientLight />
      <Nav />
      <main
        ref={main}
        className="ag-main"
        id={MAIN_ID}
        tabIndex={-1}
        aria-busy={pending || undefined}
      >
        {/* Above the page rather than in a bar of its own: the rail is this
            app's only chrome, and a second horizontal band would cost a phone
            the height the page needs. Both of these are on every screen, which
            is the whole reason they live out here. */}
        <Back />
        <div className="ag-top">
          {phone ? <Search /> : null}
          {/* Nobody who has no book yet has an amount to hide. */}
          {phone && !lite ? <AmountsToggle /> : null}
          <div className="ag-top-actions" ref={setSlot} />
        </div>
        <StaleNotice />
        {lite && page !== "import" && <BringBar />}
        {/* Inside the page column, above the body: when the tour is parked
            this is where its strip sits, on every page. The modal itself is
            fixed-position, so where it mounts does not move it. */}
        <Suspense fallback={null}>
          <Tour />
        </Suspense>
        {/* A newcomer's first look at a page: how it is used, once. */}
        <PageTip />
        {/* Any account's first look at a page that has a walk: its parts, one at a time. */}
        <PageTour />
        <TopSlot.Provider value={slot}>{children}</TopSlot.Provider>
      </main>
      <Drawer />
      {/* Questions about how the reader invests, and what they make of an app
          they have hardly seen: not for somebody who does not invest yet. */}
      {!lite && (
        <Suspense fallback={null}>
          <ProfilePrompt />
        </Suspense>
      )}
      <InstallNudge />
      {!lite && (
        <Suspense fallback={null}>
          <RatePrompt />
        </Suspense>
      )}
      <FeedbackReply />
      <ActivityBanner />
      <PullRefresh />
      <Toaster />
      <NumPad />
      {lite ? null : <HeldTicker />}
    </div>
  );
}

/**
 * One figure that is still on its way, in the cell it will land in.
 *
 * For tables whose rows are already known — the tickers a reader holds, the
 * names on their list — and whose prices are not: the row draws at once and
 * only the cell that is waiting shimmers. A figure that *could not* be fetched
 * is a different fact and still reads "n/a".
 */
export function Pending() {
  const t = useT();
  return <span className="ag-pending" role="img" aria-label={t("common.loading")} />;
}

/**
 * What a failed block says, and the one press that tries again.
 *
 * Three causes read differently: no connection (and it retries by itself the
 * moment the browser is back, which costs nothing while it is not), the price
 * source throttling us (stale-not-broken: what is cached still shows), and
 * anything else. Never the exception's own text — that is for the log.
 */
function LoadFailed({ error, retry }: { error: unknown; retry: () => void }) {
  const t = useT();
  const offline = typeof navigator !== "undefined" && navigator.onLine === false;
  useEffect(() => {
    window.addEventListener("online", retry);
    return () => window.removeEventListener("online", retry);
  }, [retry]);
  const key = offline
    ? "common.offline"
    : error instanceof ApiError && error.reason === "rate_limited"
      ? "common.rate_limited"
      : isTransient(error)
        ? "common.data_unavailable"
        : "common.failed";
  return (
    <div className="ag-note">
      <p>{t(key)}</p>
      <button className="ag-btn" onClick={retry}>
        {t("common.retry")}
      </button>
    </div>
  );
}

/** Whether the nearest `<Loaded>` is asking again behind what it shows. */
const Refreshing = createContext(false);

/**
 * True while the figures on screen are a reload's last answer and the new
 * one is out: a page dims or marks what it shows (`aria-busy`) instead of
 * swapping it for a skeleton.
 */
function useRefreshing(): boolean {
  return useContext(Refreshing);
}

/**
 * A block that dims while the query it sits under is asked again — a chart
 * whose window was changed, a sector just picked — and says so to assistive
 * tech (`aria-busy`). Its own element rather than a class on the children, so
 * a page's layout is untouched; a `className` places it where one is needed.
 */
export function Refreshable({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  const busy = useRefreshing();
  return (
    <div
      className={className ? `ag-refreshing ${className}` : "ag-refreshing"}
      aria-busy={busy || undefined}
    >
      {children}
    </div>
  );
}

/**
 * Render a query's four states once, so no page has to.
 *
 * A transient failure — the upstream throttled us, or this client asked too
 * fast — says so and offers a retry. Anything else is a defect and reads like
 * one rather than hiding behind "try again".
 */
export function Loaded<T>({
  query,
  skeleton,
  children,
}: {
  query: Query<T>;
  skeleton?: ReactNode;
  children: (data: T, reload: () => void) => ReactNode;
}) {
  const t = useT();
  if (query.state === "loading")
    return (
      <WaitingFor.Provider value={query.urls}>
        {skeleton ?? <Skeleton />}
      </WaitingFor.Provider>
    );
  if (query.state === "signed-out")
    return (
      <div className="ag-note">
        <p>{t("common.sign_in")}</p>
        <SignIn />
      </div>
    );
  if (query.state === "failed")
    return <LoadFailed error={query.error} retry={query.retry} />;
  return (
    <Refreshing.Provider value={query.refreshing === true}>
      {children(query.data, query.reload)}
    </Refreshing.Provider>
  );
}
