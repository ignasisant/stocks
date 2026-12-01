import { beforeAll, describe, expect, it, vi } from "vitest";
import type { DividendMonth } from "./api";
import { monthLabel, payerHues } from "./DividendCalendar";

beforeAll(() => {
  vi.stubGlobal("document", {
    documentElement: {},
  });
  vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => "" }));
});

const month = (
  key: string,
  payers: [string, number][],
  estimated = true,
): DividendMonth => ({
  month: key,
  total: payers.reduce((sum, [, amount]) => sum + amount, 0),
  estimated,
  payers: payers.map(([ticker, amount]) => ({ ticker, amount, declared: !estimated })),
});

describe("monthLabel", () => {
  it("names the month in the reader's language, from the string and not the zone", () => {
    expect(monthLabel("2026-03", "en", false)).toBe("Mar");
    expect(monthLabel("2026-03", "es", false).toLowerCase()).toBe("mar");
    expect(monthLabel("2027-01", "en", true)).toBe("Jan 27");
  });

  it("leaves what it cannot read as it came", () => {
    expect(monthLabel("soon", "en", false)).toBe("soon");
  });
});

describe("payerHues", () => {
  it("gives every payer one hue however many months it appears in", () => {
    const hues = payerHues([
      month("2026-03", [
        ["KO", 10],
        ["AAPL", 4],
      ]),
      month("2026-06", [["KO", 10]]),
    ]);
    expect(Object.keys(hues).sort()).toEqual(["AAPL", "KO"]);
    expect(hues.KO).not.toBe(hues.AAPL);
  });

  it("is empty for an empty calendar", () => {
    expect(payerHues([])).toEqual({});
  });
});
