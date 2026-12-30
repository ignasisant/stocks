import { describe, expect, it } from "vitest";
import { isDust, soldAll } from "./dust";
import { positionsOf } from "../pages/import/doubts";
import { tradeImpact } from "../chat/a2ui";
import { tradeReady } from "../chat/ActionCard";

describe("rounding dust", () => {
  it("a gap worth cents and a sliver of the shares is dust", () => {
    expect(isDust(0.00006789, 1.23456789, 120)).toBe(true);
  });

  it("needs both the value and the share", () => {
    expect(isDust(5, 100, 0.1)).toBe(false); // 0.50 but 5% of the shares
    expect(isDust(1, 100, 1000)).toBe(false); // 1% but 1,000 in value
  });

  it("reads minor units as a hundredth", () => {
    expect(isDust(0.05, 10, 1000, "GBX")).toBe(true); // 0.50 pounds
    expect(isDust(0.25, 12.5, 1000, "GBX")).toBe(false); // 2.50 pounds
  });

  it("a sale of everything, a hair under or over", () => {
    expect(soldAll(1.2345, 1.23456789, 120)).toBe(true);
    expect(soldAll(1.23456789, 1.2345, 120)).toBe(true);
    expect(soldAll(1.5, 1.2345, 120)).toBe(false);
    expect(soldAll(0.00001, 0, 120)).toBe(false);
  });
});

const row = (action: string, quantity: number, price: number, date: string) =>
  ({ action, quantity, price, date, ticker: "ACME", currency: "EUR" }) as never;

describe("the readers that replay", () => {
  it("the import preview closes a rounded position", () => {
    const [p] = positionsOf([
      row("buy", 1.23456789, 100, "2025-01-02"),
      row("sell", 1.2345, 120, "2025-03-01"),
    ]);
    expect(p!.held).toBe(0);
  });

  it("a hair-over sale is not a short in the preview", () => {
    const [p] = positionsOf([
      row("buy", 1.2345, 100, "2025-01-02"),
      row("sell", 1.23456789, 120, "2025-03-01"),
    ]);
    expect(p!.held).toBe(0);
  });

  it("the chat's trade figures take a hair-over sale", () => {
    const impact = tradeImpact("sell", 1.23456789, 120, [[1.2345, 100]]);
    expect(impact?.after).toBe(0);
    expect(impact?.gain?.amount).toBeCloseTo(1.23456789 * 120 - 123.45);
  });

  it("but still refuses a real oversell", () => {
    expect(tradeImpact("sell", 2, 120, [[1.2345, 100]])?.after).toBeNull();
    const form = { trade: "sell", quantity: "2", price: "120", date: "2025-03-01" };
    expect(tradeReady(form, [[1.2345, 100]])).toBe(false);
    expect(tradeReady({ ...form, quantity: "1.23456789" }, [[1.2345, 100]])).toBe(true);
  });
});
