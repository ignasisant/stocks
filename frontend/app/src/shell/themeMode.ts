/**
 * Dark, light or the system's: which set of `--ag-*` values the page wears.
 *
 * The server emits both sets (`ds.ds_vars_text(themed=True)`), keyed on
 * `data-ag-theme` on the root element, and the inline script in index.html sets
 * that attribute before the first paint from the copy kept in localStorage.
 * This module does the same work afterwards: when the account's setting
 * arrives with the session, when the reader picks another one, and when the
 * system flips while the mode is "system".
 *
 * Charts read the tokens while rendering (`shell/theme.ts`), so a change has
 * to render them again: `useThemeVersion` is what the app root subscribes to.
 */

import { useSyncExternalStore } from "react";

export type ThemeMode = "dark" | "light" | "system";

export const THEME_MODES: readonly ThemeMode[] = ["dark", "light", "system"];

/** The first frame's copy of the setting — index.html reads the same key. */
export const THEME_KEY = "ag-theme";

const LIGHT_QUERY = "(prefers-color-scheme: light)";

let version = 0;
const listeners = new Set<() => void>();

/** Anything that is not a mode is the default, which is dark. */
export function themeMode(value: unknown): ThemeMode {
  return value === "light" || value === "system" ? value : "dark";
}

function systemLight(): boolean {
  return typeof matchMedia === "function" && matchMedia(LIGHT_QUERY).matches;
}

/** The mode the page is wearing now. */
export function currentTheme(): ThemeMode {
  return themeMode(document.documentElement.getAttribute("data-ag-theme"));
}

/** What a mode comes to on this device right now. */
export function resolvedTheme(mode: ThemeMode = currentTheme()): "dark" | "light" {
  if (mode === "system") return systemLight() ? "light" : "dark";
  return mode;
}

/**
 * The browser's own chrome follows: the status bar on a phone takes
 * `theme-color`, and form controls and scrollbars take `color-scheme`.
 */
function repaint(): void {
  const root = document.documentElement;
  const page = getComputedStyle(root).getPropertyValue("--ag-surface-page").trim();
  if (page) {
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", page);
  }
  document
    .querySelector('meta[name="color-scheme"]')
    ?.setAttribute("content", resolvedTheme());
  version += 1;
  for (const listener of listeners) listener();
}

/**
 * Wear `mode` and keep it for the next load. null — an account that never
 * chose — is dark.
 */
export function applyTheme(mode: string | null | undefined): void {
  const next = themeMode(mode);
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    // Storage refused (a private window): this load is right, the next one
    // paints dark until the session says otherwise.
  }
  const root = document.documentElement;
  if (root.getAttribute("data-ag-theme") === next) return;
  root.setAttribute("data-ag-theme", next);
  repaint();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Bumps whenever the colours on screen change. */
export function themeVersion(): number {
  return version;
}

/** `themeVersion`, as a hook: render with it to re-read the tokens. */
export function useThemeVersion(): number {
  return useSyncExternalStore(subscribe, themeVersion, () => 0);
}

/** The resolved theme, for the few components that take it as a prop. */
export function useResolvedTheme(): "dark" | "light" {
  useThemeVersion();
  return resolvedTheme();
}

// The system flipping (sunset, a Control Centre toggle) only matters to a
// reader who asked to follow it; another tab picking a mode applies here too.
if (typeof window !== "undefined") {
  if (typeof matchMedia === "function") {
    matchMedia(LIGHT_QUERY).addEventListener?.("change", () => {
      if (currentTheme() === "system") repaint();
    });
  }
  window.addEventListener("storage", (event) => {
    if (event.key === THEME_KEY) applyTheme(event.newValue);
  });
}
