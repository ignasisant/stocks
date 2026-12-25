/**
 * What the sharing screens say, decided away from the markup so a test can
 * hold it: which sentence a cut of the book gets, and which one a refusal gets.
 *
 * The server's refusals are English sentences in `detail` (`api/routes/circle.py`
 * `_REFUSALS`); they are matched here to catalog keys so the reader gets their
 * own language, and anything unmatched falls back to the generic line.
 */

import type { Facets, Grant, Offer } from "../api.gen";
import { ApiError } from "./api";

export const PRESETS = ["percent", "all", "custom"] as const;
export type Preset = (typeof PRESETS)[number];

export const PERCENT: Facets = {
  composition: "weights",
  performance: true,
  amounts: false,
};
export const ALL: Facets = { composition: "weights", performance: true, amounts: true };

/** What a preset shows, for the editor to start a hand-made cut from. */
export function facetsOf(preset: Preset, custom: Facets): Facets {
  if (preset === "percent") return PERCENT;
  if (preset === "all") return ALL;
  // "Only how many" is the whole answer: no figure goes with it (the server
  // drops them too), so the form must not show one as shared.
  return custom.composition === "count"
    ? { ...custom, performance: false, amounts: false }
    : custom;
}

/**
 * The same shape the server keys an address by (`portfolio/circle.py`
 * `_ADDRESS`), so the form says no before a round trip does. Trimmed and
 * lower-cased first, as the server does.
 */
const ADDRESS =
  /^[a-z0-9!#$%&'*+=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+=?^_`{|}~-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

export function isAddress(raw: string): boolean {
  const email = raw.trim().toLowerCase();
  return (
    email.length <= 254 &&
    (email.split("@")[0] ?? "").length <= 64 &&
    ADDRESS.test(email)
  );
}

export function presetOf(value: string): Preset {
  return (PRESETS as readonly string[]).includes(value) ? (value as Preset) : "percent";
}

/** The short clause for a row: what this person sees. */
export function seesKey(facets: Facets, preset?: string): string {
  if (facets.composition === "count") return "circle.sees_count";
  if (facets.amounts) return "circle.sees_all";
  return preset === "custom" ? "circle.sees_custom" : "circle.sees_pct";
}

/** The same clause said to the reader, for the viewer's side. */
export function youSeeKey(facets: Facets, preset?: string): string {
  return seesKey(facets, preset).replace("circle.sees_", "circle.you_");
}

/** "12 Dec" in the reader's language; empty when there is no date to show. */
export function shortDate(iso: string | null | undefined, lang: string): string {
  if (!iso) return "";
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return "";
  return new Intl.DateTimeFormat(lang, { day: "numeric", month: "short" }).format(when);
}

/** The one line that says what a viewer of this cut gets to see. */
export function summaryKey(facets: Facets): string {
  if (facets.composition === "count") return "circle.shows_count";
  return facets.amounts ? "circle.shows_all" : "circle.shows_pct";
}

/** The catalog key for a refused or failed call. */
export function errorKey(error: unknown): string {
  if (!(error instanceof ApiError)) return "common.offline";
  if (error.status === 429) return "circle.err_rate";
  const detail = error.detail;
  if (detail.includes("email address")) return "circle.err_address";
  if (detail.includes("own address")) return "circle.err_self";
  if (detail.includes("people")) return "circle.err_full";
  if (detail.includes("preset")) return "circle.err_preset";
  return "circle.err_generic";
}

// ---------------------------------------------------------- invitation links

const JOIN_KEY = "ts_join";
const TOKEN = /^[A-Za-z0-9_-]{16,64}$/;

/**
 * A link's token never rides in a request URL: it is the fragment of the
 * address (`/shared#join=…`), which the browser does not send, so it reaches
 * no server log and no sign-in redirect. Whatever address it came in on, it is
 * taken out of it here, kept for this tab only (`sessionStorage` outlives the
 * round trip to the identity provider), and the bar is cleaned so history and
 * a copied address do not hold it either.
 */
export function pendingJoin(): string {
  try {
    const url = new URL(window.location.href);
    const fromHash = new URLSearchParams(url.hash.slice(1)).get("join");
    const fromQuery = url.searchParams.get("join");
    const found = fromHash ?? fromQuery;
    if (found !== null) {
      if (TOKEN.test(found)) sessionStorage.setItem(JOIN_KEY, found);
      url.searchParams.delete("join");
      const hash = new URLSearchParams(url.hash.slice(1));
      hash.delete("join");
      url.hash = hash.toString();
      window.history.replaceState(window.history.state, "", url);
    }
    return sessionStorage.getItem(JOIN_KEY) ?? "";
  } catch {
    return "";
  }
}

/** The link is spent or turned down: forget it. */
export function dropJoin(): void {
  try {
    sessionStorage.removeItem(JOIN_KEY);
  } catch {
    // Nothing kept, nothing to forget.
  }
}

/** The address an owner hands out for a token. */
export function joinLink(origin: string, token: string): string {
  return `${origin}/shared#join=${token}`;
}

// ------------------------------------------------------------ people, both ways

/** One person and the two directions with them: what they let this account
 * read (`inn`, an offer) and what this account lets them read (`out`, a
 * grant). Either can be missing; the two never depend on each other. */
export type Person = { email: string; inn: Offer | null; out: Grant | null };

/** An accepted row says more than a pending one, and a newer more than an older. */
function better<T extends { status: string; created: string }>(a: T | null, b: T): T {
  if (a === null) return b;
  const rank = (row: T) => (row.status === "accepted" ? 1 : 0);
  if (rank(a) !== rank(b)) return rank(a) > rank(b) ? a : b;
  return b.created > a.created ? b : a;
}

/**
 * The owner's list and the viewer's list joined by address, one row a person.
 *
 * A link nobody has taken (`viewer` null, `open` or `expired`) is nobody yet:
 * it stays in Settings, where links are made. Two rows for one address (an
 * invitation and a link they took) show as the one that is live. Those who are
 * waiting on the reader come first, then by address.
 */
export function peopleOf(grants: Grant[], offers: Offer[]): Person[] {
  const byEmail = new Map<string, Person>();
  const at = (raw: string) => {
    const email = raw.trim().toLowerCase();
    let person = byEmail.get(email);
    if (!person) {
      person = { email, inn: null, out: null };
      byEmail.set(email, person);
    }
    return person;
  };
  for (const offer of offers) {
    const person = at(offer.owner);
    person.inn = better(person.inn, offer);
  }
  for (const grant of grants) {
    if (!grant.viewer) continue;
    if (grant.status !== "pending" && grant.status !== "accepted") continue;
    const person = at(grant.viewer);
    person.out = better(person.out, grant);
  }
  const waiting = (p: Person) => (p.inn?.status === "pending" ? 0 : 1);
  return [...byEmail.values()].sort(
    (a, b) => waiting(a) - waiting(b) || a.email.localeCompare(b.email),
  );
}

/** The noun for a cut, as a row's headline: what is shown, not who sees it. */
export function cutKey(facets: Facets, preset?: string): string {
  return seesKey(facets, preset).replace("circle.sees_", "circle.cut_");
}

/** A steady hue for an address, so a face keeps its colour between visits. */
export function hueOf(email: string): number {
  let sum = 0;
  for (const ch of email) sum = (sum * 31 + (ch.codePointAt(0) ?? 0)) % 360;
  return sum;
}
