import { afterEach, describe, expect, it } from "vitest";
import { money, percent, price, shares } from "./format";
import { MASK, amountsHidden, hideAmounts, maskText, prose } from "./privacy";

afterEach(() => hideAmounts(false));

describe("hidden amounts", () => {
  it("hides the size of the book and nothing else", () => {
    const own = () => money(12345.6, { currency: "EUR", lang: "es", digits: 2 });
    expect(own()).toContain("12.345,60");
    hideAmounts(true);
    expect(amountsHidden()).toBe(true);
    expect(own()).toContain(MASK);
    expect(own()).toContain("€");
    expect(own()).not.toMatch(/\d/);
    expect(shares(30, { lang: "es" })).toBe(MASK);
    // A broker's own code must not blank the page, hidden or not.
    expect(money(12, { currency: "ZZZZZZ", lang: "en" })).toMatch(/^\S+ ZZZZZZ$/);
    expect(price(99.5, { currency: "USD", lang: "es", digits: 2 })).toContain("99,50");
    expect(percent(0.123, { lang: "es" })).toMatch(/12,3/);
  });

  it("does not give a loss away by its sign", () => {
    hideAmounts(true);
    const signed = (n: number) =>
      money(n, { currency: "EUR", lang: "es", signed: true });
    expect(signed(-500)).toBe(signed(500));
  });

  it("keeps a missing figure missing", () => {
    hideAmounts(true);
    expect(money(null, { currency: "EUR" })).toBeNull();
  });
});

describe("prose", () => {
  it("is untouched until amounts are hidden", () => {
    const text = "Tienes 30 acciones, 2.907,41 € (−12,3 %).";
    expect(prose(text)).toBe(text);
    hideAmounts(true);
    expect(prose(text)).toBe(`Tienes ${MASK} acciones, ${MASK} € (−12,3 %).`);
  });

  it("reads the three languages and either side of the number", () => {
    expect(maskText("€2,428 lost on 12.5 shares since 2024")).toBe(
      `€${MASK} lost on ${MASK} shares since 2024`,
    );
    expect(maskText("Hai 10 azioni per 1.500 €")).toBe(
      `Hai ${MASK} azioni per ${MASK} €`,
    );
  });
});
