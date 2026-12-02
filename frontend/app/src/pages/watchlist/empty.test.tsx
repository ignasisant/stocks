/**
 * An emptied watchlist offers the book's own names, one press away, instead
 * of a search box and nothing else.
 *
 * Rendered to static markup with no catalog: a key prints as itself.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let positions: { ticker: string; shares: number }[] = [];
vi.mock("../../shell/useApi", () => ({
  useApi: () => ({
    state: "loaded",
    data: { positions, suggestions: [] },
    reload: () => {},
  }),
}));

const { Watchlist, unfollowed } = await import("./Editor");

beforeEach(() => {
  vi.stubGlobal("window", {
    location: { pathname: "/watchlist", search: "" },
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
    removeEventListener: () => {},
    localStorage: { getItem: () => null, setItem: () => {} },
    sessionStorage: { getItem: () => null, setItem: () => {} },
  });
  vi.stubGlobal("document", { documentElement: {} });
});
afterEach(() => vi.unstubAllGlobals());

const draw = () =>
  renderToStaticMarkup(
    <Watchlist query={{ state: "loaded", data: { entries: [] }, reload: () => {} }} />,
  );

describe("an empty watchlist", () => {
  it("offers to follow what the book holds", () => {
    positions = [
      { ticker: "MSFT", shares: 3 },
      { ticker: "ASML", shares: 1 },
      { ticker: "SOLD", shares: 0 },
    ];
    const html = draw();
    expect(html).toContain("watchlist.empty_title");
    expect(html).toContain("watchlist.follow_held<");
  });

  it("says one holding in the singular", () => {
    positions = [{ ticker: "MSFT", shares: 3 }];
    expect(draw()).toContain("watchlist.follow_held_one");
  });

  it("offers nothing to follow with an empty book", () => {
    positions = [];
    const html = draw();
    expect(html).toContain("watchlist.empty_body");
    expect(html).not.toContain("watchlist.follow_held");
  });
});

describe("unfollowed", () => {
  it("is the held names not on the list, in order, named by their profile", () => {
    expect(unfollowed(new Set(["MSFT", "ASML", "NVDA"]), new Set(["NVDA"]))).toEqual([
      { ticker: "ASML", name: "" },
      { ticker: "MSFT", name: "" },
    ]);
  });
});
