/**
 * What the "before the year closes" card says about its candidates.
 *
 * One candidate takes the singular sentence, and every row says what its
 * number counts: a bare "15" beside a ticker and a loss read as anything.
 *
 * Rendered to static markup with no catalog: a key prints as itself.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { HarvestCandidate, HarvestData } from "./Harvest";

let data: HarvestData | null = null;
vi.mock("../../shell/useApi", () => ({
  useApi: () => ({ state: "loaded", data, reload: () => {} }),
}));

const { default: Harvest } = await import("./Harvest");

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

const row = (ticker: string, shares: number): HarvestCandidate => ({
  ticker,
  shares,
  loss: -500,
  saving: 95,
  blocked: 0,
  free: false,
  caution: false,
});

const draw = (candidates: HarvestCandidate[]) => {
  data = {
    candidates,
    gains: 1000,
    losses: 0,
    tax: 190,
    tax_all: 95,
    carry: 0,
    saving: 95,
    currency: "EUR",
    year: "2026",
    window: "",
    clear: "",
    crypto_clear: "",
  };
  return renderToStaticMarkup(<Harvest />);
};

describe("Harvest", () => {
  it("speaks of one position in the singular", () => {
    const html = draw([row("MSFT", 15)]);
    expect(html).toContain("portfolio.harvest_answer_one");
    expect(html).not.toMatch(/portfolio\.harvest_answer(?!_one)/);
  });

  it("keeps the plural for more than one", () => {
    const html = draw([row("MSFT", 15), row("AAPL", 3)]);
    expect(html).toMatch(/portfolio\.harvest_answer(?!_one)/);
  });

  it("names what each row's number counts", () => {
    const html = draw([row("MSFT", 15), row("AAPL", 1)]);
    expect(html).toContain("portfolio.harvest_shares<");
    expect(html).toContain("portfolio.harvest_shares_one");
  });
});
