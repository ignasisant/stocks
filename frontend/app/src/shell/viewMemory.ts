/**
 * What each screen was showing when the reader left it, so coming back to it
 * lands on the same view rather than on its defaults.
 *
 * A look at Today and back to Allocation is the same visit to Allocation: the
 * tab they had open, the broker they filtered by, the column they sorted on and
 * the window they picked are still what they want to see. Two halves keep it:
 *
 * * **The query.** A page's tab and filters that live in its URL (`?tab=tax`)
 *   are saved as the reader leaves, and a bare link back to the page — the
 *   rail, the tab bar — is pointed at them again (`router.navigate`).
 * * **The rest.** Filters, sorts and toggles a page keeps in its own state die
 *   with it when the reader moves on; `useKept` is a `useState` that writes
 *   them here and reads them back on the next mount.
 *
 * `sessionStorage`, as Amphora's table memory does: one browser tab, gone when
 * the tab is, survives a reload. A new tab, or tomorrow's visit, opens every
 * screen fresh.
 *
 * Not kept, on purpose: the window of a comparison against an index. That
 * opens on the book's first day every time (CLAUDE.md, "Index comparisons
 * start where the book starts"), so those spans stay plain `useState`.
 * Every step is best-effort: a private window or a refused quota only means
 * the screen opens on its defaults, as it always did.
 */

import {
  useCallback,
  useEffect,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";

const PREFIX = "topstocks:view:";

function store(): Storage | null {
  try {
    return typeof window === "undefined" ? null : (window.sessionStorage ?? null);
  } catch {
    return null;
  }
}

export function readView(key: string): string | null {
  try {
    return store()?.getItem(PREFIX + key) ?? null;
  } catch {
    return null;
  }
}

export function writeView(key: string, value: string): void {
  try {
    store()?.setItem(PREFIX + key, value);
  } catch {
    // Quota or a locked store: the view is simply not kept.
  }
}

/** Forget every kept view: a sign-out, so the next account opens clean. */
export function forgetViews(): void {
  const s = store();
  if (!s) return;
  try {
    const keys: string[] = [];
    for (let i = 0; i < s.length; i++) {
      const key = s.key(i);
      if (key?.startsWith(PREFIX)) keys.push(key);
    }
    for (const key of keys) s.removeItem(key);
  } catch {
    // Nothing kept is worse than nothing lost; leave it.
  }
}

/** A guard for `useKept` that accepts one of a fixed set of values. */
export function among<T>(values: readonly T[]): (value: unknown) => value is T {
  return (value): value is T => values.includes(value as T);
}

export const isString = (value: unknown): value is string => typeof value === "string";
export const isBoolean = (value: unknown): value is boolean =>
  typeof value === "boolean";

type Held<T> = { key: string | null; value: T; touched: boolean };

function load<T>(
  key: string | null,
  initial: T | (() => T),
  accept: (value: unknown) => value is T,
): T {
  if (key !== null) {
    const raw = readView(key);
    if (raw !== null) {
      try {
        const parsed: unknown = JSON.parse(raw);
        if (accept(parsed)) return parsed;
      } catch {
        // A value from an older build that no longer parses: the default.
      }
    }
  }
  return typeof initial === "function" ? (initial as () => T)() : initial;
}

/**
 * `useState` that outlives the component: the value the reader last set under
 * `key` comes back on the next mount, this browser tab only.
 *
 * Only what the reader set is written, never the default, so a default that
 * moves with the data (the latest tax year) keeps moving until they pick one.
 * `accept` is checked on the way back in: a saved value the screen no longer
 * offers — an old build's option, a broker since sold out of — is the default
 * instead. A null `key` is plain `useState`, for a component that has nothing
 * to name itself by.
 */
export function useKept<T>(
  key: string | null,
  initial: T | (() => T),
  accept: (value: unknown) => value is T,
): [T, Dispatch<SetStateAction<T>>] {
  const [held, setHeld] = useState<Held<T>>(() => ({
    key,
    value: load(key, initial, accept),
    touched: false,
  }));
  let current = held;
  if (held.key !== key) {
    // A component reused under another key reads that key's value, rather than
    // carrying the last one's over.
    current = { key, value: load(key, initial, accept), touched: false };
    setHeld(current);
  }

  useEffect(() => {
    if (current.touched && current.key !== null) {
      writeView(current.key, JSON.stringify(current.value));
    }
  }, [current]);

  const set = useCallback<Dispatch<SetStateAction<T>>>((next) => {
    setHeld((prev) => ({
      key: prev.key,
      value: typeof next === "function" ? (next as (value: T) => T)(prev.value) : next,
      touched: true,
    }));
  }, []);

  return [current.value, set];
}
