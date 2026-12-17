/**
 * A line the report only names (a bank's fund, a name and a tax id, no code)
 * reads as the name, asks for its symbol or ISIN, and offers no lookup until
 * it has one; a line the report coded is drawn as before.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { Preview } from "./api";
import { Holdings } from "./Holdings";

const preview = {
  holdings: [
    {
      row: 1,
      ticker: "CABK SMART RV EMER FI",
      isin: "",
      quantity: 12.345678,
      currency: "",
      cost: 8.01,
    },
    {
      row: 2,
      ticker: "AAPL",
      isin: "US0378331005",
      quantity: 10,
      currency: "USD",
      cost: 150,
    },
    {
      row: 3,
      ticker: "0P0001CJXT.F",
      isin: "",
      name: "CABK SMART RV EUR FI",
      quantity: 3.5,
      currency: "",
      cost: null,
    },
  ],
} as unknown as Preview;

const lines = () =>
  renderToStaticMarkup(<Holdings preview={preview} />)
    .split('<li class="im-hold">')
    .slice(1);

describe("a holdings report's lines", () => {
  it("draws a named line as its name, with a field for its code", () => {
    const [fund] = lines();
    expect(fund).toContain('<span class="im-tick">CABK SMART RV EMER FI</span>');
    expect(fund).toContain("im-hold-code");
    expect(fund).toMatch(/<button[^>]*disabled=""/);
  });

  it("leaves a coded line as it was", () => {
    const [, apple] = lines();
    expect(apple).not.toContain("im-hold-code");
    expect(apple).not.toMatch(/<button[^>]*disabled=""/);
  });

  it("shows a line found from its name beside the name the report printed", () => {
    const [, apple, fund] = lines();
    expect(fund).toContain("0P0001CJXT.F");
    // No catalog loads here, so the copy renders as its key.
    expect(fund).toContain("import.hold_printed");
    expect(fund).not.toContain("im-hold-code");
    expect(apple).not.toContain("import.hold_printed");
  });
});
