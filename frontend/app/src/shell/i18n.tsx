/**
 * Translated strings, from the catalogs the server reads (`web/locales/`).
 *
 * `/api/v1/i18n/{lang}` serves them flat with English underneath, so a key the
 * translation is missing renders in English rather than as a dotted key on
 * screen. Nothing here ships a string of its own: a literal in a component is
 * a string that exists in one language, and this app has two.
 *
 * The catalog is fetched once for the whole session and held in context. It is
 * ~2300 keys, which is one request and a few tens of kilobytes — cheaper than
 * the per-page `prefix=` filtering it replaces, which cost a request per page
 * and left the shell unable to render a label before the page loaded.
 */

import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  type ReactNode,
} from "react";
import { ApiError, BASE, get } from "./api";
import { boot } from "./boot";
import { where } from "./errors";
import { setNumberLang } from "./numbers";
import { useAmountsHidden } from "./privacy";
import { useApi } from "./useApi";

type Catalog = { lang: string; strings: Record<string, string> };

/**
 * `ready` is false until the catalog has arrived (true outside a provider);
 * `loaded` only once a real one has, so a miss against it is a real gap and
 * not a test rendering without a provider.
 */
const Strings = createContext<Catalog & { ready: boolean; loaded: boolean }>({
  lang: "en",
  strings: {},
  ready: true,
  loaded: false,
});

/** Keys reported per page load, at most: a gap in a loop is still one gap. */
const MAX_MISSING = 50;
const CATALOG_KEY = /^[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+)+$/;
/** How long a render's misses gather before they go as one request. */
const MISSING_FLUSH_MS = 2000;
const asked = new Set<string>();
let pending: string[] = [];
let pendingLang = "en";
let flushTimer: ReturnType<typeof setTimeout> | null = null;

function flushMissing(): void {
  flushTimer = null;
  const keys = pending;
  pending = [];
  if (!keys.length || typeof fetch !== "function") return;
  fetch(`${BASE}/missing-strings`, {
    method: "POST",
    credentials: "same-origin",
    keepalive: true,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lang: pendingLang, keys, where: where() }),
  }).catch(() => undefined);
}

/**
 * Send `key` to the server log as `i18n.missing` (an ERROR): it is about to be
 * drawn as its own dotted name. Once per key per page load, batched.
 */
export function reportMissing(key: string, lang: string): void {
  // Only what the server takes for a key (`routes/client_error.py`): a
  // passthrough of plain text is not a catalog gap.
  if (key.length > 120 || !CATALOG_KEY.test(key)) return;
  if (asked.has(key) || asked.size >= MAX_MISSING) return;
  asked.add(key);
  pending.push(key);
  pendingLang = lang;
  flushTimer ??= setTimeout(flushMissing, MISSING_FLUSH_MS);
}

/** Tests only: forget what was reported and drop what is queued. */
export function _resetMissing(): void {
  asked.clear();
  pending = [];
  if (flushTimer) clearTimeout(flushTimer);
  flushTimer = null;
}

export type Translate = ((
  key: string,
  slots?: Record<string, string | number>,
) => string) & {
  /** Whether the catalog has `key` — asks without reporting a miss. */
  has: (key: string) => boolean;
};

/**
 * `t("portfolio.tab_positions")`, with `{placeholder}` slots filled in.
 *
 * A missing key renders as the key itself. That is deliberate and matches the
 * Python side: a blank is invisible in review, and a dotted key on screen is a
 * bug report that writes itself — and it is also sent as one
 * (`reportMissing`). Code that only wants to know whether a key exists, to
 * fall back on purpose, asks `t.has(key)` (or `known(t, key)`) first.
 */
export function useT(): Translate {
  const { strings, lang, loaded } = useContext(Strings);
  const t = (key: string, slots?: Record<string, string | number>) => {
    let value = strings[key];
    if (value === undefined) {
      if (loaded) reportMissing(key, lang);
      value = key;
    }
    for (const [name, slot] of Object.entries(slots ?? {})) {
      value = value.replaceAll(`{${name}}`, String(slot));
    }
    return value;
  };
  t.has = (key: string) => Object.hasOwn(strings, key);
  return t;
}

/**
 * Whether `t` has `key`, for helpers typed with a plain translate function. A
 * `useT()` translator answers without reporting; any other (a test's stand-in)
 * is asked the old way.
 */
export function known(
  t: (key: string, slots?: Record<string, string | number>) => string,
  key: string,
): boolean {
  const has = (t as Partial<Translate>).has;
  return has ? has(key) : t(key) !== key;
}

/**
 * `t(key)`, or nothing when the catalogs have no entry for it.
 *
 * `useT` returns the key itself for a miss, which is the right default for a
 * hardcoded key — a dotted key on screen is a bug report that writes itself —
 * and the wrong one for keys built from upstream data, where Yahoo inventing a
 * new sector spelling tomorrow must print that spelling and not
 * `sentiment.sector_whatever`.
 */
export function maybe(
  t: (key: string, slots?: Record<string, string | number>) => string,
  key: string,
): string | undefined {
  return known(t, key) ? t(key) : undefined;
}

/**
 * What is drawn inside reads numbers and dates in `lang`, the copy unchanged.
 * For a chart inside a chat answer: the answer is written in the language of
 * the question, which need not be the account's, and a figure on the chart
 * should read like the same figure in the text beside it.
 */
export function NumbersIn({ lang, children }: { lang: string; children: ReactNode }) {
  const catalog = useContext(Strings);
  return lang === catalog.lang ? (
    <>{children}</>
  ) : (
    <Strings.Provider value={{ ...catalog, lang }}>{children}</Strings.Provider>
  );
}

/** The languages the catalogs ship — `stocks.i18n.LANGUAGES`. */
const LANGUAGES = ["en", "es", "it"];

/** `tag`'s language when a catalog ships it, else English. */
export function shippedLang(tag: string): string {
  const code = (tag.split(/[-_]/)[0] ?? "").toLowerCase();
  return LANGUAGES.includes(code) ? code : "en";
}

const PINNED = "guestLang";

/**
 * The browser's language among the ones we ship, read down the whole
 * preference list rather than its first entry: a Catalan browser lists
 * `ca, es, en`, and its reader wants the Spanish catalog, not the English
 * fallback the first entry alone would give. Spain's other co-official
 * languages land on Spanish too when nothing on the list is shipped.
 */
export function browserLang(languages: readonly string[]): string {
  const codes = languages.map((tag) => (tag.split(/[-_]/)[0] ?? "").toLowerCase());
  return (
    codes.find((code) => LANGUAGES.includes(code)) ??
    (codes.some((code) => ["ca", "gl", "eu"].includes(code)) ? "es" : "en")
  );
}

/**
 * The language a landing CTA pinned for this tab, or null.
 *
 * The landing links into the app with `?lang=` set to the language the visitor
 * was reading. The parameter would be gone after the first in-app navigation —
 * the router writes fresh query strings — so the choice is remembered in
 * `sessionStorage`, for the life of the tab. For a guest only: a signed-in
 * account has a stored preference, and a marketing link must not overrule it.
 */
export function pinnedLang(search: string, storage?: Storage | null): string | null {
  const asked = (new URLSearchParams(search).get("lang") ?? "").trim().toLowerCase();
  try {
    const store = storage ?? window.sessionStorage;
    if (LANGUAGES.includes(asked)) {
      store.setItem(PINNED, asked);
      return asked;
    }
    const kept = store.getItem(PINNED);
    return kept && LANGUAGES.includes(kept) ? kept : null;
  } catch {
    // Storage blocked: the parameter still counts on the page it arrived on.
    return LANGUAGES.includes(asked) ? asked : null;
  }
}

export function useLang(): string {
  return useContext(Strings).lang;
}

/**
 * Whether the catalog is in. For copy that is optional while it is not — a
 * loading caption — and would otherwise print its dotted keys on a slow start.
 */
export function useStringsReady(): boolean {
  return useContext(Strings).ready;
}

/** How many times a failed catalog is asked again, and the base wait between. */
const RETRIES = 5;
const RETRY_S = 3;

export function Translations({
  lang,
  children,
}: {
  lang: string;
  children: ReactNode;
}) {
  // Under the stamp the document handed out (`shell/boot`), when it did: the
  // server answers that URL as immutable for a year, the document preloads
  // it, and a repeat visit reads it from the browser's cache. Without one
  // the same route answers with an ETag and is revalidated each visit.
  // A language switched keeps the old strings up until the new ones land,
  // rather than every label going to a skeleton for the round trip.
  const catalog = useApi(
    () => get<Catalog>(`/i18n/${lang}`, { v: boot()?.i18n || undefined }),
    [lang],
    { keep: true },
  );
  // Asked again when it fails, a few times. It is asked once per session, so
  // one refusal — a 429 from a burst of tabs, a dropped connection — otherwise
  // left every label in the app as its dotted key until a reload.
  const tries = useRef(0);
  useEffect(() => {
    if (catalog.state === "loaded") tries.current = 0;
    if (catalog.state !== "failed" || tries.current >= RETRIES) return;
    tries.current += 1;
    const after =
      catalog.error instanceof ApiError ? catalog.error.retryAfter : undefined;
    const timer = setTimeout(catalog.retry, (after ?? RETRY_S * tries.current) * 1000);
    return () => clearTimeout(timer);
  }, [catalog]);
  // A catalog that will not load must not blank the app: every key falls back
  // to itself, which is ugly and still navigable. Blocking here would turn a
  // CDN hiccup into a white screen.
  const loaded = catalog.state === "loaded" ? catalog.data : null;
  // A new value when the amounts hide or show, so every component that reads
  // the catalog draws again: the formatters answer to it with no hook of theirs.
  const hidden = useAmountsHidden();
  const value = useMemo(
    () =>
      loaded
        ? { ...loaded, ready: true, loaded: true, hidden }
        : { lang, strings: {}, ready: false, loaded: false, hidden },
    [loaded, lang, hidden],
  );
  // Published before any child renders, so number helpers without a `lang`
  // argument spell figures in the same language as the words around them.
  setNumberLang(value.lang);
  // The document's own language too (WCAG 3.1.1): index.html ships `en`, and
  // a screen reader reading Spanish copy with English phonetics is noise.
  useEffect(() => {
    document.documentElement.lang = value.lang;
  }, [value.lang]);
  return <Strings.Provider value={value}>{children}</Strings.Provider>;
}
