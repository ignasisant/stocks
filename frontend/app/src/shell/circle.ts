/**
 * What the sharing screens say, decided away from the markup so a test can
 * hold it: which sentence a cut of the book gets, and which one a refusal gets.
 *
 * The server's refusals are English sentences in `detail` (`api/routes/circle.py`
 * `_REFUSALS`); they are matched here to catalog keys so the reader gets their
 * own language, and anything unmatched falls back to the generic line.
 */

import type { Facets } from "../api.gen";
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
