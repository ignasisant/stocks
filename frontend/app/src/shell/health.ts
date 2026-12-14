/**
 * How the app held up in the reader's browser, sent to the server log.
 *
 * `shell/errors` reports what threw and `shell/vitals` how a load felt. This
 * is the rest of what makes a reader give up without a word, measured where
 * only the browser can:
 *
 * - a **freeze**: the main thread blocked for a second or more, with the
 *   scripts the browser blames (Long Animation Frames; `longtask` where the
 *   browser has no LoAF) and how big the heap and the DOM were;
 * - the **tab's health as it ages**: heap, DOM nodes, visible time and long
 *   frames at 5, 15, 30 … minutes, so a leak shows as growth with tab age;
 * - a **call that hung or never arrived**: slow, timed out, or no connection
 *   (`shell/requests`, fed by `shell/api`).
 *
 * All of it goes to `POST /client-health` in small batches, which the server
 * files as `client.freeze`, `client.session` and `client.request`
 * (`routes/client_health.py`). Bounded on every axis — a few freezes, a few
 * requests, one row per milestone — because a tab stuck in a loop would
 * otherwise report on every frame. `keepalive`, best effort: a report that
 * does not arrive is one number fewer, never something a reader can notice.
 */
import { BASE } from "./api";
import { bundle } from "./errors";
import { onRequestNote, type Note } from "./requests";

const FREEZE_MS = 1000;
const MAX_FREEZES = 10;
const MAX_REQUESTS = 8;
const MILESTONES_MIN = [5, 15, 30, 60, 120, 240, 480];
/** Freezes arrive in bursts; wait a moment so one post carries the burst. */
export const BATCH_MS = 4000;
const LONG_FRAME_MS = 200;
const MAX_SCRIPTS = 3;
const MAX_BATCH = 10;

export type Entry = Record<string, unknown> & {
  kind: "freeze" | "session" | "request" | "layout";
};

interface Script {
  duration: number;
  invoker?: string;
  invokerType?: string;
  sourceFunctionName?: string;
  sourceURL?: string;
  forcedStyleAndLayoutDuration?: number;
}

interface Frame extends PerformanceEntry {
  blockingDuration?: number;
  renderStart?: number;
  scripts?: Script[];
}

type Memory = { usedJSHeapSize: number; jsHeapSizeLimit: number };

let queue: Entry[] = [];
let timer: ReturnType<typeof setTimeout> | undefined;
let freezes = 0;
let requests = 0;
const requested = new Set<string>();

/** The page, as the router names it: the first path segment, or `home`. */
export function where(): string {
  const slug = window.location.pathname.replace(/^\/+/, "").split("/")[0] ?? "";
  return (slug || "home").slice(0, 40);
}

const round = (n: number) => Math.round(n);

function heap(): { heap_mb?: number; heap_limit_mb?: number } {
  const memory = (performance as Performance & { memory?: Memory }).memory;
  if (!memory) return {};
  return {
    heap_mb: round(memory.usedJSHeapSize / 1e6),
    heap_limit_mb: round(memory.jsHeapSizeLimit / 1e6),
  };
}

const domNodes = () => document.getElementsByTagName("*").length;

/** Send what is queued, now. */
export function flush(): void {
  clearTimeout(timer);
  timer = undefined;
  while (queue.length > 0) {
    const events = queue.slice(0, MAX_BATCH);
    queue = queue.slice(MAX_BATCH);
    fetch(`${BASE}/client-health`, {
      method: "POST",
      credentials: "same-origin",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ events, bundle: bundle() }),
    }).catch(() => undefined);
  }
}

export function enqueue(entry: Entry, now = false): void {
  queue.push(entry);
  if (now || queue.length >= MAX_BATCH) flush();
  else timer ??= setTimeout(flush, BATCH_MS);
}

/** The scripts a frame blames, longest first: `invoker → function @ file (ms)`. */
export function blame(frame: Frame): string[] {
  return [...(frame.scripts ?? [])]
    .sort((a, b) => b.duration - a.duration)
    .slice(0, MAX_SCRIPTS)
    .map((s) => {
      const file = (s.sourceURL ?? "").split("?")[0]?.split("/").pop() ?? "";
      const at = file ? ` @ ${file}` : "";
      const fn = s.sourceFunctionName || "anonymous";
      return `${s.invoker || s.invokerType || "?"} → ${fn}${at} (${round(s.duration)}ms)`.slice(
        0,
        200,
      );
    });
}

function freeze(frame: Frame): void {
  // A frame that blocked for 0 ms spans a paused renderer (sleep, an occluded
  // window), not work.
  if (frame.blockingDuration === 0) return;
  if (frame.duration < FREEZE_MS || freezes >= MAX_FREEZES) return;
  freezes += 1;
  const scripts = frame.scripts ?? [];
  const end = frame.startTime + frame.duration;
  const nav = navigator as Navigator & { deviceMemory?: number };
  enqueue({
    kind: "freeze",
    where: where(),
    ms: round(frame.duration),
    blocking_ms: round(frame.blockingDuration ?? frame.duration),
    since_load_ms: round(frame.startTime),
    index: freezes,
    visible: document.visibilityState === "visible",
    scripts: blame(frame),
    script_ms: frame.scripts
      ? round(scripts.reduce((t, s) => t + s.duration, 0))
      : undefined,
    render_ms: frame.renderStart ? round(end - frame.renderStart) : undefined,
    layout_ms: frame.scripts
      ? round(scripts.reduce((t, s) => t + (s.forcedStyleAndLayoutDuration ?? 0), 0))
      : undefined,
    dom_nodes: domNodes(),
    heap_mb: heap().heap_mb,
    cores: nav.hardwareConcurrency,
    device_gb: nav.deviceMemory,
  });
}

/** What the tab has done since it opened, for the milestone rows. */
interface Totals {
  long_frames: number;
  freezes: number;
  blocking_ms: number;
}
const zero = (): Totals => ({ long_frames: 0, freezes: 0, blocking_ms: 0 });

function observeFrames(totals: () => Totals[]): PerformanceObserver | null {
  const Observer = (window as { PerformanceObserver?: typeof PerformanceObserver })
    .PerformanceObserver;
  const supported = Observer?.supportedEntryTypes ?? [];
  const entryType = ["long-animation-frame", "longtask"].find((t) =>
    supported.includes(t),
  );
  if (!Observer || !entryType) return null;
  const observer = new Observer((list) => {
    for (const frame of list.getEntries() as Frame[]) {
      if (frame.blockingDuration === 0) continue;
      if (frame.duration >= LONG_FRAME_MS) {
        const blocking = round(frame.blockingDuration ?? frame.duration - 50);
        for (const t of totals()) {
          t.long_frames += 1;
          if (frame.duration >= FREEZE_MS) t.freezes += 1;
          t.blocking_ms += blocking;
        }
      }
      freeze(frame);
    }
  });
  observer.observe({ type: entryType, buffered: true });
  return observer;
}

function request(note: Note): void {
  if (typeof navigator !== "undefined" && navigator.onLine === false) return;
  const key = `${note.method} ${note.url.split("?")[0]} ${note.outcome}`;
  if (requested.has(key) || requests >= MAX_REQUESTS) return;
  requested.add(key);
  requests += 1;
  const path = note.url.startsWith(BASE) ? note.url.slice(BASE.length) : note.url;
  enqueue({
    kind: "request",
    where: where(),
    method: note.method,
    path: path.slice(0, 200),
    ms: round(note.ms),
    outcome: note.outcome,
  });
}

/** Start measuring. Called once, at boot. */
export function watchHealth(): void {
  if (typeof window === "undefined" || typeof fetch !== "function") return;
  try {
    const total = zero();
    let window_ = zero();
    observeFrames(() => [total, window_]);
    onRequestNote(request);

    let visibleMs = 0;
    let visibleSince: number | null = null;
    const onVisibility = () => {
      if (document.visibilityState === "visible") visibleSince ??= performance.now();
      else {
        if (visibleSince !== null) visibleMs += performance.now() - visibleSince;
        visibleSince = null;
        flush();
      }
    };
    onVisibility();
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", flush);

    MILESTONES_MIN.forEach((minutes) => {
      setTimeout(
        () => {
          const now = visibleSince === null ? 0 : performance.now() - visibleSince;
          enqueue(
            {
              kind: "session",
              where: where(),
              milestone_min: minutes,
              visible_ms: round(visibleMs + now),
              dom_nodes: domNodes(),
              ...heap(),
              ...total,
              window_long_frames: window_.long_frames,
              window_freezes: window_.freezes,
              window_blocking_ms: window_.blocking_ms,
            },
            true,
          );
          window_ = zero();
        },
        Math.max(0, minutes * 60_000 - performance.now()),
      );
    });
  } catch {
    /* measuring must never stop the app from starting */
  }
}

/** Tests only. */
export function _reset(): void {
  clearTimeout(timer);
  timer = undefined;
  queue = [];
  freezes = 0;
  requests = 0;
  requested.clear();
  onRequestNote(undefined);
}
