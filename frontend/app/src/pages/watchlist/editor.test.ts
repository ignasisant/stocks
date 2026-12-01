import { describe, expect, it } from "vitest";

import { ordered, parsed, passes } from "./Editor";

describe("a watchlist number field's edit", () => {
  it("sends what changed", () => {
    expect(parsed("12.5", 10)).toBe(12.5);
  });

  it("reads a comma decimal the way half the readers type it", () => {
    expect(parsed("12,5", null)).toBe(12.5);
  });

  it("clears with an empty box, which is 0 on the wire", () => {
    expect(parsed("", 10)).toBe(0);
  });

  it("sends nothing for no change, and nothing it cannot read", () => {
    expect(parsed("10", 10)).toBeUndefined();
    expect(parsed("", null)).toBeUndefined();
    expect(parsed("abc", 10)).toBeUndefined();
    expect(parsed("-3", 10)).toBeUndefined();
  });
});

const entry = (ticker: string, over: Partial<Parameters<typeof passes>[0]> = {}) => ({
  ticker,
  name: "",
  favorite: false,
  tags: [] as string[],
  shares: null,
  cost: null,
  is_crypto: false,
  ...over,
});

describe("the watchlist's one filter", () => {
  const book = new Set(["MSFT"]);
  const chip = entry("ASML", { tags: ["Semis"], favorite: true });
  const loose = entry("msft");

  it("shows a group regardless of how its name is cased", () => {
    expect(passes(chip, "tag:semis", book)).toBe(true);
    expect(passes(loose, "tag:semis", book)).toBe(false);
  });

  it("finds what the book holds by symbol, whatever its case", () => {
    expect(passes(loose, "held", book)).toBe(true);
    expect(passes(chip, "held", book)).toBe(false);
  });

  it("splits favourites and names in no group", () => {
    expect(passes(chip, "fav", book)).toBe(true);
    expect(passes(loose, "none", book)).toBe(true);
    expect(passes(chip, "none", book)).toBe(false);
    expect(passes(loose, "all", book)).toBe(true);
  });
});

describe("the watchlist's order", () => {
  it("puts favourites first and keeps the list's own order otherwise", () => {
    const rows = [
      entry("A"),
      entry("B", { favorite: true }),
      entry("C"),
      entry("D", { favorite: true }),
    ];
    expect(ordered(rows).map((row) => row.ticker)).toEqual(["B", "D", "A", "C"]);
  });
});
