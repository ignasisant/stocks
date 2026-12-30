/** What the pad offers above its keys while a trade is typed: a wrong one is a
 *  wrong figure in the ledger. Static markup never shows it, so the field is
 *  stood in for and its props read. */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { type Draft, TradeForm } from "./AddTrade";

const seen = vi.hoisted(() => [] as { quick?: { text: string }[] }[]);
vi.mock("../../ui/NumPad", () => ({
  NumberInput: (props: { quick?: { text: string }[] }) => {
    seen.push(props);
    return null;
  },
}));

/** The quick texts of quantity and price. */
function quicks(over: Partial<Draft>) {
  seen.length = 0;
  const draft: Draft = {
    side: "sell",
    date: "2026-12-30",
    quantity: "",
    price: "",
    fee: "",
    currency: "EUR",
    ...over,
  };
  renderToStaticMarkup(
    <TradeForm
      defaults={{ currency: "EUR", price: 309.4, held: 31.7413 }}
      draft={draft}
      onCancel={() => {}}
      onDraft={() => {}}
      onReview={() => {}}
      ready={false}
      today="2026-12-30"
    />,
  );
  return seen.slice(0, 2).map((p) => (p.quick ?? []).map((q) => q.text));
}

describe("a trade's quick presses", () => {
  it("sell parts of what is held, at the price of now", () => {
    expect(quicks({})).toEqual([["7.935325", "15.87065", "31.7413"], ["309.4"]]);
  });

  it("offer no holding on a buy, and no price for another day or currency", () => {
    expect(quicks({ side: "buy" })[0]).toEqual([]);
    expect(quicks({ date: "2026-12-01" })[1]).toEqual([]);
    expect(quicks({ currency: "USD" })[1]).toEqual([]);
  });
});
