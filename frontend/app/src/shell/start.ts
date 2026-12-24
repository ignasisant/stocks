import type { Prefs } from "./session";

/**
 * What an account with no book of its own sees (`prefs.start`, decided by the
 * server's `onboarding.start`): nothing but the way to bring one in ("gate"),
 * or, for somebody who does not invest yet, a smaller app that does without
 * one ("lite"). Everybody else has the whole app, and none of this applies.
 */

// Whether the reader is halfway through the gate. A commit refreshes the
// session with every other query, and its answer (this account has a book)
// would open the app over the screen that says the book is saved.
let holding = false;

export function holdGate(on: boolean): void {
  holding = on;
}

/** `start` as the shell should act on it: the gate stays until it lets go. */
export function startNow(start: Prefs["start"]): Prefs["start"] {
  return holding && !start ? "gate" : start;
}

/** What stands where the page would. */
export type Screen = "page" | "gate" | "lite" | "locked";

/** The smaller app's menu, and the phone bar's part of it. */
export const LITE: readonly string[] = [
  "home",
  "learn",
  "watchlist",
  "ticker",
  "shared",
  "profile",
];
// Not the ticker page: the search box above every screen is its way in, and a
// sixth button cuts the others' names short.
export const LITE_BOTTOM: readonly string[] = ["home", "learn", "watchlist"];

/** Reached by a link somebody sent, whatever this account holds: a portfolio
 *  another reader shared with it. */
const SENT = "shared";

/**
 * What to draw for `page`. The gate lets through what somebody was sent a link
 * to, and the account's own page, which holds the language, the sign-out and
 * the deletion: a first screen nobody can leave is a trap.
 */
export function screenAt(
  start: Prefs["start"],
  page: string,
  params: URLSearchParams,
): Screen {
  if (page === SENT) return "page";
  if (start === "gate") {
    if (page === "ticker") return params.get("ticker") ? "page" : "gate";
    return page === "learn" || page === "profile" ? "page" : "gate";
  }
  if (start === "lite") {
    if (page === "home") return "lite";
    return page === "import" || LITE.includes(page) ? "page" : "locked";
  }
  return "page";
}
