/**
 * Who is asking, and what they have set.
 *
 * Both come from the API — `/me` names the caller, `/prefs` carries the
 * settings — and both are needed before the first page renders: the language
 * decides which catalog to fetch and the reporting currency decides what every
 * figure on screen means. So this is the one place the app waits on the
 * network before showing anything.
 *
 * The app is account-only: every session it renders under is somebody signed
 * in. `/me` still answers "guest" for a caller without one (a cookie that
 * lapsed, the Vite dev server), and that caller gets the sign-in wall rather
 * than the app.
 */

import { createContext, useContext, type ReactNode } from "react";
import { get, seed } from "./api";
import { boot } from "./boot";
import { useApi, type Query } from "./useApi";
import { startNow } from "./start";

/** What `/me` answers. `sign_in` is null on a deployment with no provider. */
export type Me = {
  kind: "session" | "token" | "guest";
  email?: string | null;
  /** The identity provider's display name, for a signed-in caller. */
  name?: string | null;
  sign_in?: string | null;
  /** Whether this account is on the bank connection's allowlist. */
  bank?: boolean;
};

/** A signed-in caller. */
export type Account = {
  kind: "session" | "token";
  email: string | null;
  name?: string | null;
};

export type Prefs = {
  currency: string;
  display_name?: string | null;
  birth_date?: string | null;
  language: string | null;
  tax_residence: string | null;
  tax_filing_status: string;
  tax_other_income: number;
  tax_niit: boolean;
  tax_church_rate: number;
  tax_subnational_rate: number;
  /** The Friday email, on for every imported book until switched off. */
  notify_weekly_email: boolean;
  notify_alerts: boolean;
  /** The assistant's answers sampled for an automated quality check. */
  review_answers: boolean;
  chat_panel_open: boolean;
  /** Dark, light or the system's; null (never chosen) is dark (`shell/themeMode`). */
  theme?: "dark" | "light" | "system" | null;
  /** What is switched on, put away. */
  setup_card_dismissed: boolean;
  /** What to do first, put away — a different card and a different decision. */
  onboarding_dismissed: boolean;
  /** "Don't ask again" on the investor-profile nudge. */
  profile_prompt_off: boolean;
  /** The one-time rating prompt was shown, answered or not (`RatePrompt`). */
  rate_prompt_done?: boolean;
  /** Home offers the tour once, after the first real import (`TourOffer`). */
  tour_offer?: boolean;
  /** Pages still owed their first-visit tip (`PageTip`). */
  page_tips?: string[];
  /** Pages whose spotlight walk was taken or closed (`PageTour`). */
  page_tours_seen?: string[];
  /**
   * What an account with no book sees (`onboarding.start`): "gate" is the one
   * screen that brings a portfolio in, "lite" the app for somebody who does
   * not invest yet, null the whole app.
   */
  start?: "gate" | "lite" | null;
  /** Home's cards in the reader's order; null is the default page. */
  home_layout: { id: string; hidden: boolean }[] | null;
  notify_briefing?: boolean;
  /** The IANA zone the scheduled runs keep time in; null until the app sent one. */
  timezone?: string | null;
  /** The scheduled runs (`briefing`, the one summary a day), defaults filled in. */
  schedules?: Record<string, Schedule>;
};

/**
 * One scheduled run: on or off, its local "HH:MM", its weekdays (Monday = 0).
 * `close` sends it after the US close instead, the time kept for going back.
 */
export type Schedule = { on: boolean; time: string; days: number[]; close?: boolean };

/** The signed-in account, its settings and a refetch. */
export type Session = {
  me: Account;
  prefs: Prefs;
  reload: () => void;
  signIn: string | null;
  /** Whether the bank connection is this account's to use. */
  bank: boolean;
};

const Current = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(Current);
  if (!session) throw new Error("useSession outside <WithSession>");
  return session;
}

/** The reporting currency — what every money figure on screen is quoted in. */
export function useCurrency(): string {
  return useSession().prefs.currency;
}

/** The signed-in account. */
export function useAccount(): Account {
  return useSession().me;
}

/**
 * Whether to offer the bank connection — the allowlist's answer for this
 * reader. False is the common case and means the entry stays out of the rail;
 * the API refuses the routes regardless, so this decides a door, not access.
 */
export function useBank(): boolean {
  return useSession().bank;
}

/** Where to send somebody who wants an account, or null when no IdP is set up. */
export function useSignIn(): string | null {
  return useSession().signIn;
}

export type Screen = "pending" | "app" | "wall" | "offline";

/**
 * Which of four screens a session query means — as a pure function.
 *
 * Extracted from the component because this is the part worth testing and
 * there is no DOM in this project's test run. `failed` and `signed-out` stay
 * apart: folding the two would make an outage read as a login wall. A loaded
 * `/me` that names no account is the wall too — the app has nothing to show
 * a caller without one.
 */
export function screenFor(state: Query<unknown>["state"], me?: Me): Screen {
  switch (state) {
    case "loading":
      return "pending";
    case "loaded":
      return me?.kind === "guest" ? "wall" : "app";
    case "signed-out":
      return "wall";
    case "failed":
      return "offline";
  }
}

/** Build the session a provider hands down. Pure, so a test can call it. */
export function sessionFrom(me: Me, prefs: Prefs, reload: () => void): Session {
  const signIn = me.sign_in ?? null;
  // Absent reads as false, so an older API — or one with no bank configured
  // at all, which omits nothing but answers false — leaves the entry hidden.
  const bank = me.bank === true;
  return {
    // Never built for a guest (`screenFor` walls it off first).
    me: {
      kind: me.kind === "token" ? "token" : "session",
      email: me.email ?? null,
      name: me.name ?? null,
    },
    prefs,
    reload,
    signIn,
    bank,
  };
}

let seeded = false;

/**
 * The pair as the document carried it, into the memo — once per page load.
 * Once: StrictMode runs the fetcher twice, and the second run must read the
 * same copy, not re-seed over a reload that already forgot it.
 */
function seedFromDocument(): void {
  if (seeded) return;
  seeded = true;
  const carried = boot();
  if (!carried) return;
  seed("/me", carried.me);
  seed("/prefs", carried.prefs);
}

/**
 * Resolve the session, then render the app under it — or the wall, for a
 * caller with no account.
 */
export function WithSession({
  children,
  wall,
  offline,
  pending,
}: {
  children: (session: Session) => ReactNode;
  /**
   * Shown for a caller with no account, given where to sign in (`/me`'s
   * `sign_in`; null when `/me` itself was refused).
   */
  wall: (signIn: string | null) => ReactNode;
  /** Shown when the session itself could not be fetched — and why. */
  offline: (retry: () => void, error: unknown) => ReactNode;
  pending: ReactNode;
}) {
  // Both at once: neither answer is needed to ask for the other, and the
  // pair is the one wait the app has before it shows anything. Usually no
  // wait at all: the document carried both, and the first ask reads them
  // from the memo. A reload forgets that copy and asks the server.
  const query = useApi(async () => {
    seedFromDocument();
    const [me, prefs] = await Promise.all([get<Me>("/me"), get<Prefs>("/prefs")]);
    return { me, prefs };
  }, []);
  const loaded = query.state === "loaded" ? query.data.me : undefined;
  const screen = screenFor(query.state, loaded);
  if (screen === "pending") return <>{pending}</>;
  if (screen === "wall") return <>{wall(loaded?.sign_in ?? null)}</>;
  if (query.state === "failed") return <>{offline(query.retry, query.error)}</>;
  if (query.state !== "loaded") return <>{pending}</>; // unreachable; narrows T
  const prefs = { ...query.data.prefs, start: startNow(query.data.prefs.start) };
  const session = sessionFrom(query.data.me, prefs, query.reload);
  return <Current.Provider value={session}>{children(session)}</Current.Provider>;
}
