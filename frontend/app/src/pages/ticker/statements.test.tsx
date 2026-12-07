import { describe, expect, it } from "vitest";
import { drift, healthBand } from "./Statements";

const m = (year: string, gross: number | null) => ({
  year,
  gross,
  operating: null,
  net: null,
  fcf: null,
});

describe("margin drift", () => {
  it("is the last margin minus the first, skipping years without one", () => {
    expect(drift([m("2021", 40), m("2022", null), m("2023", 46)], "gross")).toBe(6);
  });

  it("needs two years to say anything", () => {
    expect(drift([m("2023", 40)], "gross")).toBeNull();
    expect(drift([m("2023", 40), m("2024", null)], "gross")).toBeNull();
  });
});

describe("health band", () => {
  it("follows Piotroski: 7-9 strong, 0-3 weak", () => {
    expect([9, 7, 6, 4, 3, 0].map(healthBand)).toEqual([
      "strong",
      "strong",
      "mixed",
      "mixed",
      "weak",
      "weak",
    ]);
  });
});
