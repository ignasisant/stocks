/**
 * The day tile's breadth: every held name has a place in the count.
 *
 * A cold quote board once read "1 up · 6 down" over a 47-name book — the
 * other 40 had no quote yet and fell off both sides. They are counted as
 * waiting now, with a grey share of the bar, instead of vanishing.
 *
 * Rendered to static markup with no catalog: a key prints as itself.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MoverTally } from "./Glance";

beforeEach(() => {
  vi.stubGlobal("window", {
    location: { pathname: "/", search: "" },
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
    removeEventListener: () => {},
    localStorage: { getItem: () => null, setItem: () => {} },
  });
  vi.stubGlobal("document", { documentElement: {} });
});
afterEach(() => vi.unstubAllGlobals());

describe("MoverTally", () => {
  it("says how many names are still waiting for a price", () => {
    const html = renderToStaticMarkup(<MoverTally up={1} down={6} waiting={40} />);
    expect(html).toContain("home.movers_waiting");
    expect(html).toContain('class="hm-tally-bar-rest" style="flex-grow:40"');
    expect(html).not.toContain("home.movers_flat");
  });

  it("keeps the two-part line when every name moved", () => {
    const html = renderToStaticMarkup(<MoverTally up={9} down={38} />);
    expect(html).not.toContain("home.movers_waiting");
    expect(html).not.toContain("hm-tally-bar-rest");
  });

  it("counts a priced name that did not move as flat", () => {
    const html = renderToStaticMarkup(<MoverTally up={3} down={2} flat={1} />);
    expect(html).toContain("home.movers_flat");
    expect(html).toContain('style="flex-grow:1"');
  });
});
