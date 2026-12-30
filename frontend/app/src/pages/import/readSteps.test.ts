import { describe, expect, it } from "vitest";
import { BEFORE, STEPS, reached, shareOf } from "./readSteps";

describe("shareOf", () => {
  it("never goes back from one step to the next, nor claims to be done", () => {
    let last = 0;
    for (const step of STEPS)
      for (const spent of [0, 1, 5, 60]) {
        const share = shareOf({ ...BEFORE, step, spent });
        expect(share).toBeGreaterThanOrEqual(last);
        last = share;
      }
    expect(last).toBeLessThan(1);
    expect(last).toBeGreaterThan(0.95);
  });

  it("moves with the count when it is ahead of the clock", () => {
    const at = { ...BEFORE, step: "companies" as const, total: 10 };
    expect(shareOf({ ...at, done: 8 })).toBeGreaterThan(shareOf({ ...at, done: 2 }));
  });

  it("paces a step by how long it took last time", () => {
    const at = { ...BEFORE, step: "check" as const, spent: 5 };
    expect(shareOf({ ...at, expected: 6 })).toBeGreaterThan(shareOf(at));
  });
});

describe("reached", () => {
  it("tells a step done from the one under way and one to come", () => {
    expect(reached("read", "check")).toBeLessThan(0);
    expect(reached("check", "check")).toBe(0);
    expect(reached("totals", "check")).toBeGreaterThan(0);
  });
});
