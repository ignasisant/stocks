/**
 * Where `shell/api` says a call took too long or never arrived.
 *
 * Its own file so `api` can report without importing `health`, which posts
 * through `api`'s base path: one listener, set at boot, and nothing happens
 * with none (tests, the share page).
 */
export type Outcome = "slow" | "timeout" | "network";

export type Note = { method: string; url: string; ms: number; outcome: Outcome };

/** A call that answered, but later than a reader waits without wondering. */
const SLOW_MS = 8_000;

let listener: ((note: Note) => void) | undefined;

export function onRequestNote(fn: ((note: Note) => void) | undefined): void {
  listener = fn;
}

/** The outcome worth a report, or none: a quick answer says nothing. */
export function settle(
  ms: number,
  failure?: "timeout" | "network",
): Outcome | undefined {
  if (failure) return failure;
  return ms >= SLOW_MS ? "slow" : undefined;
}

let hides = 0;
let watched: Document | undefined;

/**
 * Taken when a call goes out, for `leftView` when it ends.
 *
 * iOS freezes a Home Screen app in the background, timers and all: a call
 * that was out when the phone locked "times out" when it is unlocked, with
 * the whole time away as its duration (prod: eight 50-minute timeouts from one
 * resume, every one of them answered again in under a second). Such a call
 * says how long the reader was gone, not how the server did.
 */
export function viewMark(): number {
  if (typeof document === "undefined") return 0;
  if (watched !== document) {
    watched = document;
    const page = document;
    page.addEventListener("visibilitychange", () => {
      if (page.visibilityState === "hidden") hides += 1;
    });
  }
  return document.visibilityState === "hidden" ? -1 : hides;
}

/** Whether the page was out of view at any point since `mark` was taken. */
export function leftView(mark: number): boolean {
  if (typeof document === "undefined") return false;
  return mark !== hides || document.visibilityState === "hidden";
}

export function noteRequest(note: Note): void {
  try {
    listener?.(note);
  } catch {
    /* a report must never break the call it describes */
  }
}
