/**
 * The theme switch: what it writes on the root, the browser chrome it keeps in
 * step, and the version the app root re-renders on. No DOM here, so the few
 * pieces it touches are stood in for.
 */

import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";

const attrs = new Map<string, string>();
const metas: Record<string, string> = {
  "theme-color": "#18161C",
  "color-scheme": "dark",
};
const stored = new Map<string, string>();
let systemLight = false;
const PAGE = { dark: "#18161C", light: "#F5F4F7" };

vi.stubGlobal("document", {
  documentElement: {
    getAttribute: (name: string) => attrs.get(name) ?? null,
    setAttribute: (name: string, value: string) => attrs.set(name, value),
  },
  querySelector: (selector: string) => {
    const name = /name="([^"]+)"/.exec(selector)?.[1] ?? "";
    return { setAttribute: (_: string, value: string) => (metas[name] = value) };
  },
});
vi.stubGlobal("getComputedStyle", () => ({
  getPropertyValue: () => {
    const mode = attrs.get("data-ag-theme");
    const light = mode === "light" || (mode === "system" && systemLight);
    return light ? PAGE.light : PAGE.dark;
  },
}));
vi.stubGlobal("matchMedia", () => ({
  matches: systemLight,
  addEventListener: () => {},
}));
vi.stubGlobal("localStorage", {
  getItem: (key: string) => stored.get(key) ?? null,
  setItem: (key: string, value: string) => stored.set(key, value),
});

const mode = await import("./themeMode");

afterAll(() => vi.unstubAllGlobals());

beforeEach(() => {
  attrs.set("data-ag-theme", "dark");
  stored.clear();
  systemLight = false;
});

describe("applyTheme", () => {
  it("wears the mode, keeps it for the next load and repaints the chrome", () => {
    mode.applyTheme("light");
    expect(attrs.get("data-ag-theme")).toBe("light");
    expect(stored.get(mode.THEME_KEY)).toBe("light");
    expect(metas["theme-color"]).toBe(PAGE.light);
    expect(metas["color-scheme"]).toBe("light");

    mode.applyTheme("dark");
    expect(metas["theme-color"]).toBe(PAGE.dark);
    expect(metas["color-scheme"]).toBe("dark");
  });

  it("reads anything that is not a mode, null included, as dark", () => {
    mode.applyTheme("light");
    mode.applyTheme(null);
    expect(attrs.get("data-ag-theme")).toBe("dark");
    mode.applyTheme("blue");
    expect(stored.get(mode.THEME_KEY)).toBe("dark");
  });

  it("resolves system against the device", () => {
    systemLight = true;
    mode.applyTheme("system");
    expect(mode.resolvedTheme()).toBe("light");
    expect(metas["color-scheme"]).toBe("light");
    systemLight = false;
    expect(mode.resolvedTheme()).toBe("dark");
  });

  it("repaints only on a change, so the app root renders once per switch", () => {
    const before = mode.themeVersion();
    mode.applyTheme("light");
    mode.applyTheme("light");
    expect(mode.themeVersion()).toBe(before + 1);
    mode.applyTheme("system");
    expect(mode.themeVersion()).toBe(before + 2);
  });
});
