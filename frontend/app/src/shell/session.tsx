/**
 * Who is asking, and what they have set.
 *
 * Both come from the API — `/me` names the caller, `/prefs` carries the
 * settings — and both are needed before the first page renders: the language
 * decides which catalog to fetch and the reporting currency decides what every
 * figure on screen means. So this is the one place the app waits on the
 * network before showing anything.
 *
 * There are two shapes of caller and the type says so. A **guest** is an
 * anonymous visitor reading the shared demo book — the state the landing's call
 * to action has always dropped people into, and the reason this app can live at
 * `/` at all. An **account** is somebody signed in. What separates them is not
 * a flag a screen may ignore: a guest has no address, so anything that would
 * name one has to be unreachable rather than defensive, which is what
 * `useAccount()` is for.
 */

import { createContext, useContext, type ReactNode } from "react";
import { get, seed } from "./api";
import { boot } from "./boot";
import { useApi, type Query } from "./useApi";

/** What `/me` answers. `sign_in` is null on a deployment with no provider. */
export type Me = {
  kind: "session" | "token" | "guest";
  email?: string | null;
  sign_in?: string | null;
  /** Whether this account is on the bank connection's allowlist. */
  bank?: boolean;
};

/** A caller with an address. Never a guest — that is the whole point. */
export type Account = { kind: "session" | "token"; email: string | null };

export type Prefs = {
  currency: string;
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

/**
 * Settings and a refetch on both arms, `me` on only one.
 *
 * That asymmetry is deliberate and is the reason this is a union rather than an
 * optional field. Every `useCurrency()` call site reads `prefs`, which both arms
 * have, so a guest Portfolio renders its money without a single edit. The five
 * places that read an address do not compile any more, which is correct: two of
 * them already wrote `me.email ?? ""` into a confirmation box, and under an
 * optional field a guest would have been shown an empty-address "type your
 * email to confirm" rather than a sign-in.
 */
export type Session = {
  prefs: Prefs;
  reload: () => void;
  signIn: string | null;
  /**
   * Whether the bank connection is this reader's to use. On both arms rather
   * than on the account, because the rail asks the question before it knows
   * which arm it is on, and a guest's answer is simply no.
   */
  bank: boolean;
} & ({ guest: true; me: null } | { guest: false; me: Account });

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

/** True for an anonymous visitor reading the shared demo book. */
export function useGuest(): boolean {
  return useSession().guest;
}

/**
 * The signed-in account, or a crash.
 *
 * A crash rather than a null, because every caller wants an address and there
 * is no sensible thing to render without one. Mount these behind
 * `<SignedInOnly>` and this never fires; leave one unguarded and it fires on
 * the first guest instead of quietly confirming a destructive act against "".
 */
export function useAccount(): Account {
  const session = useSession();
  if (session.guest) {
    throw new Error("useAccount under a guest — mount this behind <SignedInOnly>");
  }
  return session.me;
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
 * apart: `/me` answers "guest" rather than 401, so signed-out is rare, and
 * folding the two would make an outage read as a login wall.
 */
export function screenFor(state: Query<unknown>["state"]): Screen {
  switch (state) {
    case "loading":
      return "pending";
    case "loaded":
      return "app";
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
  if (me.kind === "guest") {
    return { guest: true, me: null, prefs, reload, signIn, bank: false };
  }
  return {
    guest: false,
    me: { kind: me.kind, email: me.email ?? null },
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
 * Resolve the session, then render the app under it.
 *
 * Named for what it does rather than for who it lets in: it renders for
 * guests too.
 */
export function WithSession({
  children,
  wall,
  offline,
  pending,
}: {
  children: (session: Session) => ReactNode;
  /** Shown for a `signed-out` query — an unexpected state, not the guest one. */
  wall: ReactNode;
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
  const screen = screenFor(query.state);
  if (screen === "pending") return <>{pending}</>;
  if (screen === "wall") return <>{wall}</>;
  if (query.state === "failed") return <>{offline(query.retry, query.error)}</>;
  if (query.state !== "loaded") return <>{pending}</>; // unreachable; narrows T
  const session = sessionFrom(query.data.me, query.data.prefs, query.reload);
  return <Current.Provider value={session}>{children(session)}</Current.Provider>;
}
