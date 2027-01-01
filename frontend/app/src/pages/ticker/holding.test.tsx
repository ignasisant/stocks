/**
 * The coin's harvest line dates the buy-back by the rule that applies: the
 * likely one-year one for crypto (Spain) has its own sentence, and a country
 * with no rule for coins gets no date.
 *
 * Rendered to static markup with no catalog: a key prints as itself.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.stubGlobal("window", {
  location: { pathname: "/", search: "" },
  matchMedia: () => ({ matches: false }),
  addEventListener: () => {},
  removeEventListener: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
});

const { HoldingSection } = await import("./Crypto");

const draw = (
  window: string | null,
  clear_on: string | null,
  swap: { ticker: string; correlation: number } | null = null,
) =>
  renderToStaticMarkup(
    <HoldingSection
      coin="ETH"
      holding={{
        ticker: "ETH-EUR",
        held: true,
        crypto_weight: 0.5,
        crypto_share: 0.2,
        sizing: "over",
        custody: ["Kraken"],
        harvest: {
          loss: -1000,
          saving: 0,
          currency: "EUR",
          blocked: false,
          window,
          clear_on,
          swap,
        },
      }}
    />,
  );

describe("the coin's harvest line", () => {
  it("says the one-year rule is likely, not certain", () => {
    expect(draw("1y", "2028-01-02")).toContain("ticker.harvest_window_1y");
  });

  it("keeps the plain sentence under a rule that names coins", () => {
    const html = draw("30d", "2027-02-01");
    expect(html).toContain("ticker.harvest_window");
    expect(html).not.toContain("harvest_window_1y");
  });

  it("gives no date where no rule reaches a coin", () => {
    expect(draw(null, null)).not.toContain("harvest_window");
  });

  it("links the coin to move into, and says nothing without one", () => {
    const html = draw("1y", "2028-01-02", { ticker: "BTC-EUR", correlation: 0.89 });
    expect(html).toContain("ticker.harvest_swap");
    expect(html).toContain("BTC-EUR");
    expect(draw("1y", "2028-01-02")).not.toContain("harvest_swap");
  });
});
