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
export const SLOW_MS = 8_000;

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

export function noteRequest(note: Note): void {
  try {
    listener?.(note);
  } catch {
    /* a report must never break the call it describes */
  }
}
