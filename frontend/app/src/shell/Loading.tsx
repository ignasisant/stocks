/**
 * What the shell says while a page is loading — and that it finished.
 *
 * A wait that holds still reads as a hang. Each of these keeps showing that
 * the work is alive (seconds climbing, a bar the server moves, a glyph that
 * pulses), says what is being done in words rather than "loading", and ends
 * with a close the reader can see: the banner says "Done" before it goes, the
 * stale line says "updated", content fades in where the grey bars were.
 *
 * - `ActivityBanner`: the corner banner, for requests out past
 *   `activity.SLOW_MS`. Its bar follows the server's own download when it has
 *   one (`shell/progress`); below it, a line to learn something from about
 *   what is loading (`shell/tips`), and a hint once the wait runs long.
 * - `StaleNotice`: figures older than they look — the server's stale answers,
 *   and the last visit's figures drawn while the live ones are out — with the
 *   re-ask counting down, then the press to ask again once nothing will.
 *   Both corner cards close with an ✕, until the reader changes screen: on a
 *   phone they cover what is being read.
 * - `Skeleton`: a block on its way, captioned with what it waits for after a
 *   few seconds, and whatever replaces it faded in.
 * - `PageLoading`: one card in place of a whole page of skeletons, while
 *   nothing on the page has anything to show yet — what it is loading, what
 *   has already landed, one bar. The corner banner stays quiet meanwhile.
 *
 * Under reduced motion every one still changes — text, counts, a slow opacity
 * pulse — it only stops sliding.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { createPortal } from "react-dom";
import { useStringsReady, useT } from "./i18n";
import { kindOf, useActivity, useVisit } from "./activity";
import { Icon } from "./Icon";
import { barShare, useServerProgress } from "./progress";
import { useKeptSince, useRetry, useStaleSince, useUpdatingSince } from "./freshness";
import { retryNow } from "./useApi";
import { usePresence } from "./useSheet";
import { useTip } from "./tips";
import "../ui/ui.css";

/** Re-render every `every` ms while it is not null; returns the time now. */
function useNow(every: number | null): number {
  const [, tick] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    if (every === null) return;
    const id = window.setInterval(tick, every);
    return () => window.clearInterval(id);
  }, [every]);
  return Date.now();
}

function reducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

/** How long "Done" stays up once everything has landed. */
const DONE_MS = 900;

/** Seconds into a wait at which it says what to do if it never ends. Before
 * that the tip line keeps the reader company (`shell/tips`): "still going"
 * told them nothing the climbing seconds did not. */
const HINTS: [number, string][] = [[60, "activity.hint_very_long"]];

let holds = 0;
const holdListeners = new Set<() => void>();

function subscribeHolds(fn: () => void): () => void {
  holdListeners.add(fn);
  return () => {
    holdListeners.delete(fn);
  };
}

function setHolds(n: number): void {
  holds = n;
  holdListeners.forEach((fn) => fn());
}

/**
 * Keep the corner banner out while `on`: this place already says what it waits
 * for, and the banner would cover what is about to land there.
 */
export function useQuietBanner(on: boolean): void {
  useEffect(() => {
    if (!on) return;
    setHolds(holds + 1);
    return () => setHolds(holds - 1);
  }, [on]);
}

/** Whether something else is saying it, and the corner banner should keep out. */
function useActivityHeld(): boolean {
  return useSyncExternalStore(
    subscribeHolds,
    () => holds > 0,
    () => false,
  );
}

const STEPS: Record<string, string> = {
  "prices.tail": "activity.step_tail",
  "prices.rebase": "activity.step_rebase",
  "prices.full": "activity.step_full",
};

/** The hint for a wait `seconds` long, or the server's own estimate. */
export function hintFor(seconds: number, expected: number | null): string | null {
  if (expected !== null && expected >= 3) return "activity.expected";
  return HINTS.find(([at]) => seconds >= at)?.[1] ?? null;
}

/** The ✕ on a corner card. */
function Close({ onPress }: { onPress: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      className="ag-status-close"
      aria-label={t("common.close")}
      onClick={onPress}
    >
      <Icon name="close" size={16} />
    </button>
  );
}

/**
 * The corner banner: what is taking a while, how long it has, and how far
 * along it is.
 *
 * Silent until a request has been out for `activity.SLOW_MS` — a page that
 * answers promptly never shows it. Bottom-left on a phone would sit on the tab
 * bar, so it is bottom-right everywhere, above the assistant's button. It
 * slides in, and when the last request lands it says so for a moment before
 * it slides back out the way it came; a reader leaving the screen is not a
 * finish, so that one just goes.
 */
function Banner() {
  const t = useT();
  const activity = useActivity();
  // A page's own loading card already says all this, in the middle of the
  // screen: two progress reports for one wait is one too many.
  const held = useActivityHeld();
  const busy = activity.slow.length > 0 && !held;
  // Closed by the reader: stays closed for this screen, over the gaps between
  // one wave of requests and the next.
  const visit = useVisit();
  const [closedAt, setClosedAt] = useState<number | null>(null);
  const closed = closedAt === visit;
  // Nothing slow left. A reader who left the screen (`activity.forget`, which
  // zeroes the count) did not see anything finish; anything else did — even
  // if the content that landed has fired a few quick requests of its own.
  const finished = !busy && activity.total > 0;
  const [done, setDone] = useState(false);
  const shown = useRef(activity);
  if (busy) shown.current = activity;
  const was = useRef(false);
  useEffect(() => {
    if (busy) {
      was.current = true;
      setDone(false);
      return;
    }
    if (!was.current) return;
    was.current = false;
    if (!finished) return;
    setDone(true);
    const id = window.setTimeout(() => setDone(false), DONE_MS);
    return () => window.clearTimeout(id);
  }, [busy, finished]);
  const { mounted, leaving } = usePresence((busy || done) && !closed);
  const job = useServerProgress(busy);
  const now = useNow(busy ? 1000 : null);
  // "Loading data" under the title "Loading" says it twice: only the kinds
  // that name what is coming are listed.
  const named = shown.current.slow.filter((kind) => kind !== "activity.other");
  const tip = useTip(named[0] ?? "activity.other", busy);
  if (!mounted) return null;

  const { since } = shown.current;
  const seconds = since === null ? 0 : Math.max(0, Math.floor((now - since) / 1000));
  const finishing = !busy;
  const { share, measured } = finishing
    ? { share: 1, measured: true }
    : barShare(job, shown.current.done, shown.current.total);
  const hint = finishing ? null : hintFor(seconds, job?.expected_s ?? null);
  const step = job ? STEPS[job.step] : undefined;
  return (
    <div
      className="ag-activity"
      role="status"
      aria-live="polite"
      data-leaving={leaving || undefined}
      data-done={finishing || undefined}
    >
      <div className="ag-activity-head">
        <span className="ag-activity-title">
          <span className="ag-activity-glyph" aria-hidden="true">
            {finishing ? "✓" : "✻"}
          </span>
          {t(finishing ? "activity.done" : "activity.title")}
        </span>
        {finishing ? null : (
          <span className="ag-activity-side">
            <span className="ag-activity-count" aria-hidden="true">
              {t("common.seconds", { s: seconds })}
            </span>
            <Close onPress={() => setClosedAt(visit)} />
          </span>
        )}
      </div>
      {finishing || named.length === 0 ? null : (
        <ul className="ag-activity-list">
          {named.slice(0, 3).map((kind) => (
            <li key={kind}>{t(kind)}</li>
          ))}
        </ul>
      )}
      {step && job && !finishing ? (
        <p className="ag-activity-step">
          {t(step)}
          {job.total > 0
            ? ` · ${t("activity.names", { done: job.done, total: job.total })}`
            : null}
        </p>
      ) : null}
      <div
        className="ag-activity-bar"
        aria-hidden="true"
        data-sweep={share === null || undefined}
        data-guess={(share !== null && !measured) || undefined}
      >
        {share === null ? null : (
          <div style={{ width: `${Math.round(share * 100)}%` }} />
        )}
      </div>
      {tip && !finishing ? <Tip text={t(tip)} /> : null}
      {hint ? (
        <p className="ag-activity-hint">
          {t(hint, { s: Math.round(job?.expected_s ?? 0) })}
        </p>
      ) : null}
    </div>
  );
}

/**
 * The corner the app's own state is said in: what it is working on (`Banner`)
 * and how old the figures on screen are (`StaleNotice`), stacked, over the
 * page instead of in it. In the page's column the line about the figures
 * pushed every screen down a second after it opened and pulled it back when
 * the live ones landed, under whatever was being read.
 */
let statusHost: HTMLElement | null = null;
const hostListeners = new Set<() => void>();

function setStatusHost(host: HTMLElement | null): void {
  statusHost = host;
  hostListeners.forEach((fn) => fn());
}

function subscribeHost(fn: () => void): () => void {
  hostListeners.add(fn);
  return () => {
    hostListeners.delete(fn);
  };
}

function useStatusHost(): HTMLElement | null {
  return useSyncExternalStore(
    subscribeHost,
    () => statusHost,
    () => null,
  );
}

export function ActivityBanner() {
  return (
    <div className="ag-status" ref={setStatusHost}>
      <Banner />
    </div>
  );
}

/**
 * The line to learn from while waiting. Kept out of the live region: a screen
 * reader would otherwise read a new fact out every few seconds, over the
 * progress it is there to report.
 */
function Tip({ text }: { text: string }) {
  return (
    <p className="ag-activity-tip" aria-hidden="true">
      {text}
    </p>
  );
}

/** How long "Data updated" stays once the stale line has nothing to say. */
const FRESH_MS = 2500;
/** Last visit's figures say so only past this: most live answers beat it. */
const KEPT_MS = 1000;
/** "Retrying…" stays at least this long after a press: an answer back in a
 * few milliseconds would otherwise leave the press looking ignored. */
const PRESS_MS = 800;

function formatWhen(at: number): string {
  return new Date(at).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

/**
 * One line, on every screen, whenever a figure on it is older than it looks.
 *
 * The API says so per response (`X-Data-Stale-Since`) when the price source
 * refused and the last good data stood in; this reads the oldest such mark and
 * goes away on its own once a live answer replaces it. Figures that are only
 * old while the server downloads newer ones (`X-Data-Updating-Since`) get the
 * same line without the blame: "updating", never "not answering". Here rather than in each
 * card because the same download feeds half the cards on a screen, and one
 * sentence beats six badges saying the same thing.
 *
 * It also says what is being done about it: the seconds to the next re-ask,
 * that one is out, or — once `useApi` has stopped asking — a press to ask
 * again now. When the figures come back live it says that, briefly, rather
 * than just vanishing. And the last visit's figures (`shell/keep`), drawn
 * while the live ones are out, say whose they are past a second.
 */
export function StaleNotice() {
  const t = useT();
  // Said in the status corner; in the page's own column only where no shell
  // has mounted one.
  const host = useStatusHost();
  // While a page's loading card is up nothing is on screen to be old yet, and
  // the card already says the wait is being worked on: a retry countdown above
  // it is a second, scarier report of the same wait. Held, the line keeps out
  // — and since it never showed, there is no "live again" to say afterwards.
  const held = useActivityHeld();
  const refused = useStaleSince();
  const updating = useUpdatingSince();
  const since = held ? null : (refused ?? updating);
  const retry = useRetry();
  const keptSince = useKeptSince();
  const kept = held ? null : keptSince;
  const now = useNow(since !== null && retry.due !== null ? 1000 : null);

  const [pressed, setPressed] = useState(false);
  useEffect(() => {
    if (!pressed) return;
    const id = window.setTimeout(() => setPressed(false), PRESS_MS);
    return () => window.clearTimeout(id);
  }, [pressed]);
  const press = () => {
    setPressed(true);
    retryNow();
  };

  const [fresh, setFresh] = useState(false);
  const wasStale = useRef(false);
  useEffect(() => {
    if (since !== null) {
      wasStale.current = true;
      setFresh(false);
      return;
    }
    if (!wasStale.current) return;
    wasStale.current = false;
    setFresh(true);
    const id = window.setTimeout(() => setFresh(false), FRESH_MS);
    return () => window.clearTimeout(id);
  }, [since]);

  const [keptShown, setKeptShown] = useState(false);
  useEffect(() => {
    if (kept === null) {
      setKeptShown(false);
      return;
    }
    const id = window.setTimeout(() => setKeptShown(true), KEPT_MS);
    return () => window.clearTimeout(id);
  }, [kept]);

  const stale = since !== null;
  const keptLine = !stale && kept !== null && keptShown;
  // Closed by the reader: stays closed for this screen. Pulling to refresh
  // still asks again where the line's own press is gone with it.
  const visit = useVisit();
  const [closedAt, setClosedAt] = useState<number | null>(null);
  const closed = closedAt === visit;
  const open = (stale || keptLine || fresh) && !closed;
  const { mounted, leaving } = usePresence(open);
  const last = useRef<"stale" | "updating" | "kept" | "fresh">("fresh");
  if (stale) last.current = refused !== null ? "stale" : "updating";
  else if (keptLine) last.current = "kept";
  else if (fresh) last.current = "fresh";
  if (!mounted) return null;

  const mode = last.current;
  const line = (
    <p
      className="ag-stale"
      role="status"
      data-mode={mode}
      data-leaving={leaving || undefined}
    >
      {mode === "fresh" ? null : <Close onPress={() => setClosedAt(visit)} />}
      {(mode === "stale" || mode === "updating") && since !== null ? (
        <>
          <span>
            {t(mode === "stale" ? "common.stale_notice" : "common.updating_notice", {
              when: formatWhen(since),
            })}
          </span>{" "}
          {retry.asking || pressed ? (
            <span className="ag-stale-next">
              <span className="ag-work-glyph" aria-hidden="true">
                ✻
              </span>{" "}
              {t("common.stale_asking")}
            </span>
          ) : retry.due !== null ? (
            <span className="ag-stale-next">
              {t("common.stale_next", {
                s: Math.max(1, Math.ceil((retry.due - now) / 1000)),
              })}
            </span>
          ) : (
            <button type="button" className="ag-stale-retry" onClick={press}>
              {t("common.stale_retry")}
            </button>
          )}
        </>
      ) : mode === "kept" && kept !== null ? (
        <>
          <span className="ag-work-glyph" aria-hidden="true">
            ✻
          </span>{" "}
          {t("common.kept_notice", { when: formatWhen(kept) })}
        </>
      ) : (
        <>
          <span className="ag-stale-ok" aria-hidden="true">
            ✓
          </span>{" "}
          {t("common.fresh_again")}
        </>
      )}
    </p>
  );
  return host ? createPortal(line, host) : line;
}

/**
 * What a block on its way is waiting for: the URLs its fetch asked for
 * (`useApi`'s loading state), handed down by `Loaded` to whatever skeleton it
 * draws — so a page's own skeleton gets the caption too, as long as it draws
 * a `Skeleton` somewhere inside.
 */
export const WaitingFor = createContext<string[] | undefined>(undefined);

/** Seconds before a skeleton says what it waits for, and before its count. */
const CAPTION_S = 3;
const COUNT_S = 8;
/** A skeleton seen for less than this is replaced without a fade: a flash of
 * grey and a fade on top of it is two motions for one thing. */
const FADE_AFTER_MS = 400;
const FADE_MS = 200;

/**
 * Fade in what replaces `ref`'s element once it unmounts — the content that
 * landed where the grey bars were.
 *
 * The neighbours are read on every commit; at unmount, a microtask later (once
 * React has put the new content in), whatever now sits between them in the
 * same parent is what arrived. A skeleton still on the page then was
 * StrictMode re-running effects, and nothing fades.
 */
function useArrivalFade(ref: React.RefObject<HTMLElement | null>, since: number): void {
  const spot = useRef<{ parent: Node; prev: Node | null; next: Node | null } | null>(
    null,
  );
  useLayoutEffect(() => {
    const el = ref.current;
    if (el?.parentNode)
      spot.current = {
        parent: el.parentNode,
        prev: el.previousSibling,
        next: el.nextSibling,
      };
  });
  useEffect(() => {
    const el = ref.current;
    return () => {
      const at = spot.current;
      if (!at || !el || Date.now() - since < FADE_AFTER_MS || reducedMotion()) return;
      queueMicrotask(() => {
        if (el.isConnected || !(at.parent as Element).isConnected) return;
        const { parent, prev, next } = at;
        if (
          (prev && prev.parentNode !== parent) ||
          (next && next.parentNode !== parent)
        )
          return;
        let node = prev ? prev.nextSibling : parent.firstChild;
        while (node && node !== next) {
          if (node instanceof HTMLElement && typeof node.animate === "function")
            node.animate([{ opacity: 0 }, { opacity: 1 }], {
              duration: FADE_MS,
              easing: "cubic-bezier(0.2, 0, 0, 1)",
            });
          node = node.nextSibling;
        }
      });
    };
  }, [ref, since]);
}

/** A paragraph on its way: its last line stops short, as a paragraph's does. */
function Lines({ rows }: { rows: number }) {
  return (
    <div className="ag-skeleton-lines">
      {Array.from({ length: rows }, (_, i) => (
        <div className="ag-skeleton-row" data-w="text" key={i} />
      ))}
    </div>
  );
}

/**
 * A block of the page that is still loading — the shape of what is coming.
 *
 * A status with the word in it, not a hidden shape: the grey bars are all a
 * sighted reader needs, and without the word a screen reader hears nothing
 * where the block will land. Past a few seconds the bars say what they are
 * waiting for ("Downloading prices…"), and past a few more how long it has
 * been: a block that has said nothing for ten seconds looks broken. `shape`
 * lays the bars out like what they stand in for (`ag-skeleton-*` classes):
 * `list` is rows of a mark, a name over a line and what trails them; `text` is
 * a paragraph; `thread` is questions and answers. `label` says the wait in the
 * block's own words ("Reading the memory…") where the request has no name in
 * `activity.*`.
 */
export function Skeleton({
  rows = 3,
  shape,
  label,
}: {
  rows?: number;
  shape?: "kpis" | "table" | "chart" | "list" | "text" | "thread";
  label?: string;
}) {
  const t = useT();
  const ready = useStringsReady();
  const urls = useContext(WaitingFor);
  const [start] = useState(() => Date.now());
  const ref = useRef<HTMLDivElement>(null);
  const now = useNow(1000);
  useArrivalFade(ref, start);
  const seconds = Math.floor((now - start) / 1000);
  const kind = urls?.[0] ? kindOf(urls[0]) : "activity.other";
  const what = t(kind);
  const watch = useContext(SkeletonWatch);
  // Before paint, so a slot knows it is waiting on the very frame it shows.
  useLayoutEffect(() => watch?.(kind), [watch, kind]);
  return (
    <div className="ag-skeleton" role="status" ref={ref} data-shape={shape}>
      <span className="ag-sr">{label ?? t("common.loading")}</span>
      {shape === "kpis" ? (
        <div className="ag-skeleton-kpis">
          {Array.from({ length: rows }, (_, i) => (
            <div className="ag-skeleton-kpi" key={i}>
              <div className="ag-skeleton-row" data-w="label" />
              <div className="ag-skeleton-row" data-w="figure" />
            </div>
          ))}
        </div>
      ) : shape === "chart" ? (
        <div className="ag-skeleton-row" data-w="chart" />
      ) : shape === "list" ? (
        Array.from({ length: rows }, (_, i) => (
          <div className="ag-skeleton-item" key={i}>
            <span className="ag-skeleton-row" data-w="mark" />
            <span className="ag-skeleton-lines">
              <span className="ag-skeleton-row" data-w="name" />
              <span className="ag-skeleton-row" data-w="line" />
            </span>
            <span className="ag-skeleton-row" data-w="tail" />
          </div>
        ))
      ) : shape === "thread" ? (
        Array.from({ length: rows }, (_, i) => (
          <div className="ag-skeleton-turn" key={i}>
            <div className="ag-skeleton-row" data-w="asked" />
            <Lines rows={4} />
          </div>
        ))
      ) : shape === "text" ? (
        <Lines rows={rows} />
      ) : (
        Array.from({ length: rows }, (_, i) => (
          <div
            className="ag-skeleton-row"
            data-cells={shape === "table" || undefined}
            key={i}
          >
            {shape === "table" ? (
              <>
                <span />
                <span />
                <span />
              </>
            ) : null}
          </div>
        ))
      )}
      {/* Bars only while the strings are still on their way: the caption
          would read `common.waiting_for · common.seconds`. */}
      {seconds >= CAPTION_S && ready ? (
        <span className="ag-skeleton-cap" aria-hidden="true">
          <span className="ag-work-glyph">✻</span>
          {label ?? t("common.waiting_for", { what })}
          {seconds >= COUNT_S ? (
            <span className="ag-skeleton-secs">
              {t("common.seconds", { s: seconds })}
            </span>
          ) : null}
        </span>
      ) : null}
    </div>
  );
}

/**
 * Where a `Skeleton` says it is on the page: a slot that wants to know whether
 * what it holds is still on its way provides this, and every skeleton drawn
 * inside it registers what it waits for (an `activity.*` key) for as long as
 * it is up. The returned function takes the registration back.
 */
export const SkeletonWatch = createContext<((kind: string) => () => void) | undefined>(
  undefined,
);

/**
 * The skeletons inside one block, live: `watch` goes into `SkeletonWatch`,
 * `waiting` is what the first of them waits for, or null once none is up.
 */
export function useSkeletonWatch(): {
  watch: (kind: string) => () => void;
  waiting: string | null;
} {
  const [kinds, setKinds] = useState<readonly string[]>([]);
  const watch = useCallback((kind: string) => {
    setKinds((prev) => [...prev, kind]);
    return () =>
      setKinds((prev) => {
        const at = prev.indexOf(kind);
        return at < 0 ? prev : [...prev.slice(0, at), ...prev.slice(at + 1)];
      });
  }, []);
  return { watch, waiting: kinds[0] ?? null };
}

export type LoadingStep = {
  id: string;
  /** What the reader calls this part of the page ("Market"). */
  label: string;
  /** What it still waits for (an `activity.*` key); null once it is in. */
  waiting: string | null;
};

/**
 * The whole page's wait in one card, for while nothing on it has landed.
 *
 * A screen of grey bars, each captioned "Pricing your portfolio… 60 s", says
 * the same thing eight times and shows nothing moving. This says it once: the
 * seconds, one bar (the server's own count when its download has one, else
 * the parts landed), and the parts of the page — ticked as each comes in,
 * pulsing with what it waits for while it does not. The page swaps it for
 * itself the moment anything has something to show (Home's `hm-wait`).
 *
 * It fades in a moment late, so a page that answers at once never shows it.
 * While it is up, the corner banner keeps out.
 */
export function PageLoading({ title, steps }: { title: string; steps: LoadingStep[] }) {
  const t = useT();
  const [start] = useState(() => Date.now());
  const now = useNow(1000);
  useQuietBanner(true);
  const job = useServerProgress(true);
  const seconds = Math.max(0, Math.floor((now - start) / 1000));
  const landed = steps.filter((step) => step.waiting === null).length;
  const { share, measured } = barShare(job, landed, steps.length);
  const hint = hintFor(seconds, job?.expected_s ?? null);
  const serverStep = job ? STEPS[job.step] : undefined;
  // Picked once: a topic switching each time a part lands would flick the
  // line away before it is read.
  const [topic] = useState(
    () =>
      steps.find((step) => step.waiting && step.waiting !== "activity.other")
        ?.waiting ?? "activity.other",
  );
  const tip = useTip(topic, true);
  return (
    <section className="ag-page-loading" role="status" aria-live="polite">
      <div className="ag-page-loading-head">
        <h2 className="ag-page-loading-title">
          <span className="ag-activity-glyph" aria-hidden="true">
            ✻
          </span>
          {title}
        </h2>
        <span className="ag-page-loading-meta" aria-hidden="true">
          {steps.length > 1
            ? `${t("activity.parts", { done: landed, total: steps.length })} · `
            : null}
          {t("common.seconds", { s: seconds })}
        </span>
      </div>
      <div
        className="ag-activity-bar ag-page-loading-bar"
        aria-hidden="true"
        data-sweep={share === null || undefined}
        data-guess={(share !== null && !measured) || undefined}
      >
        {share === null ? null : (
          // A sliver even at nothing measured: an empty track reads as stuck.
          <div style={{ width: `${Math.max(4, Math.round(share * 100))}%` }} />
        )}
      </div>
      {serverStep && job ? (
        <p className="ag-page-loading-server">
          {t(serverStep)}
          {job.total > 0
            ? ` · ${t("activity.names", { done: job.done, total: job.total })}`
            : null}
        </p>
      ) : null}
      {steps.length > 0 ? (
        // In the page's own order: a part that lands keeps its row.
        <ol className="ag-page-loading-steps">
          {steps.map((step) => (
            <li key={step.id} data-done={step.waiting === null || undefined}>
              <span className="ag-page-loading-mark" aria-hidden="true">
                {step.waiting === null ? "✓" : "✻"}
              </span>
              <span className="ag-page-loading-label">{step.label}</span>
              {step.waiting === null ? (
                <span className="ag-page-loading-what">{t("activity.done")}</span>
              ) : step.waiting === "activity.other" ? (
                // "Loading data" beside a part that is loading says nothing.
                <span className="ag-sr">{t("common.loading")}</span>
              ) : (
                <span className="ag-page-loading-what">{t(step.waiting)}</span>
              )}
            </li>
          ))}
        </ol>
      ) : null}
      {tip ? <Tip text={t(tip)} /> : null}
      {hint ? (
        <p className="ag-activity-hint">
          {t(hint, { s: Math.round(job?.expected_s ?? 0) })}
        </p>
      ) : null}
    </section>
  );
}
