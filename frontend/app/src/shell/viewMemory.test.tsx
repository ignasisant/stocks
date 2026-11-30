/**
 * `useKept` is `useState` that outlives its component, this tab only: what
 * the reader set comes back on the next mount, what they never touched does
 * not stick, and a saved value the screen no longer offers is its default.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { among, forgetViews, readView, useKept, writeView } from "./viewMemory";

function session() {
  const items = new Map<string, string>();
  return {
    get length() {
      return items.size;
    },
    key: (i: number) => [...items.keys()][i] ?? null,
    getItem: (k: string) => items.get(k) ?? null,
    setItem: (k: string, v: string) => void items.set(k, v),
    removeItem: (k: string) => void items.delete(k),
  };
}

const TABS = ["day", "week", "year"] as const;

function Probe({ id }: { id: string | null }) {
  const [tab] = useKept(id, "day", among(TABS));
  return <b>{tab}</b>;
}

beforeEach(() => vi.stubGlobal("window", { sessionStorage: session() }));
afterEach(() => vi.unstubAllGlobals());

describe("useKept", () => {
  it("opens on the default when nothing was kept", () => {
    expect(renderToStaticMarkup(<Probe id="t.span" />)).toBe("<b>day</b>");
  });

  it("reads back what was kept under its key", () => {
    writeView("t.span", JSON.stringify("week"));
    expect(renderToStaticMarkup(<Probe id="t.span" />)).toBe("<b>week</b>");
  });

  it("falls back to the default for a value the screen no longer offers", () => {
    writeView("t.span", JSON.stringify("decade"));
    expect(renderToStaticMarkup(<Probe id="t.span" />)).toBe("<b>day</b>");
    writeView("t.span", "{not json");
    expect(renderToStaticMarkup(<Probe id="t.span" />)).toBe("<b>day</b>");
  });

  it("is plain state without a key", () => {
    writeView("null", JSON.stringify("year"));
    expect(renderToStaticMarkup(<Probe id={null} />)).toBe("<b>day</b>");
  });
});

describe("forgetViews", () => {
  it("drops every kept view and nothing else", () => {
    writeView("t.span", JSON.stringify("week"));
    const store = (window as unknown as { sessionStorage: Storage }).sessionStorage;
    store.setItem("other", "x");
    forgetViews();
    expect(readView("t.span")).toBeNull();
    expect(store.getItem("other")).toBe("x");
  });
});

describe("without a store", () => {
  it("opens on the default and never throws", () => {
    vi.stubGlobal("window", {
      get sessionStorage(): Storage {
        throw new Error("blocked");
      },
    });
    writeView("t.span", JSON.stringify("week"));
    expect(readView("t.span")).toBeNull();
    expect(renderToStaticMarkup(<Probe id="t.span" />)).toBe("<b>day</b>");
  });
});
