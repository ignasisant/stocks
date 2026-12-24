import { describe, expect, it } from "vitest";
import { currencyOf, draftOf, draftProblem, rowOf } from "./typed";
import type { Draft } from "./typed";

const draft = (extra: Partial<Draft> = {}): Draft => ({
  ticker: "AAPL",
  action: "buy",
  date: "2025-03-03",
  quantity: "10",
  price: "150,25",
  currency: "USD",
  ...extra,
});

describe("a typed row", () => {
  it("names the first thing missing", () => {
    expect(draftProblem(draft({ ticker: "", price: "" }))).toBe(
      "import.rv_need_company",
    );
    expect(draftProblem(draft({ date: "" }))).toBe("import.rv_need_date");
    expect(draftProblem(draft({ quantity: "0" }))).toBe("import.rv_need_shares");
    expect(draftProblem(draft({ price: "" }))).toBe("import.rv_need_price");
    expect(draftProblem(draft({ date: "2999-01-01" }))).toBe("import.hold_future");
    expect(draftProblem(draft())).toBeNull();
  });

  it("asks a payment for its amount and not for shares", () => {
    const paid = draft({ action: "dividend", quantity: "" });
    expect(draftProblem(paid)).toBeNull();
    expect(rowOf(paid, null)).toMatchObject({ quantity: 0, price: 150.25 });
  });

  it("keeps the fee and the note of the row it corrects", () => {
    const from = { ...rowOf(draft(), null, "revolut Apple"), fee: 1.5 };
    const again = rowOf({ ...draftOf(from), price: "15" }, from);
    expect(again).toMatchObject({ fee: 1.5, note: "revolut Apple", price: 15 });
  });

  it("shows a figure back with the reader's own decimal mark", () => {
    const from = rowOf(draft({ quantity: "0,125" }), null);
    const shown = draftOf(from, ",");
    expect(shown).toMatchObject({ quantity: "0,125", price: "150,25" });
    expect(rowOf(shown, from)).toMatchObject({ quantity: 0.125, price: 150.25 });
  });

  it("offers the currency the listing is quoted in", () => {
    expect(currencyOf("AAPL", "EUR")).toBe("USD");
    expect(currencyOf("SAN.MC", "USD")).toBe("EUR");
    expect(currencyOf("BTC-GBP", "EUR")).toBe("GBP");
    expect(currencyOf("ABC.XX", "EUR")).toBe("EUR");
  });
});
