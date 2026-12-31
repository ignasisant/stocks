import { describe, expect, it } from "vitest";
import { oddsLabel } from "../../shell/format";
import { goalOffer, parseAmount, planOffer, projectionSeries } from "./Projection";
import type { Projection, ProjectionPlan } from "./api";

describe("parseAmount", () => {
  it("reads both decimal conventions and thousands dots", () => {
    expect(parseAmount("150000")).toBe(150000);
    expect(parseAmount("150.000")).toBe(150000);
    expect(parseAmount("1.500,5")).toBe(1500.5);
    expect(parseAmount("1,500.5")).toBe(1500.5);
    expect(parseAmount("3900,75")).toBe(3900.75);
    expect(parseAmount("200 000 €")).toBe(200000);
  });

  it("refuses what is not an amount", () => {
    expect(parseAmount("")).toBeNull();
    expect(parseAmount("abc")).toBeNull();
    expect(parseAmount("-5")).toBeNull();
  });
});

describe("projectionSeries", () => {
  const labels = {
    actual: "a",
    invested: "i",
    p90: "p90",
    p50: "p50",
    p10: "p10",
    contributed: "c",
  };
  const data = {
    base: "EUR",
    years: 1,
    start_value: 150,
    sleeves: [],
    correlation: null,
    crypto_weight: 0,
    real: false,
    inflation: 0.02,
    target: null,
    target_probability: null,
    target_date: null,
    monthly: 0,
    monthly_suggested: 0,
    plan: null,
    dates: ["2026-09-27", "2026-10-27", "2026-11-27"],
    p10: [150, 140, 130],
    p25: [150, 145, 140],
    p50: [150, 152, 154],
    p75: [150, 158, 165],
    p90: [150, 165, 180],
    contributed: [150, 150, 150],
    history_dates: ["2026-07-31", "2026-08-31"],
    history_value: [100, 120],
    history_invested: [90, 100],
  };

  it("runs the past into today and the fan out of it, on one axis", () => {
    const lines = projectionSeries(data, labels);
    const byLabel = Object.fromEntries(lines.map((l) => [l.label, l.points]));
    expect(byLabel["a"]).toEqual([100, 120, 150, null, null]);
    expect(byLabel["i"]).toEqual([90, 100, null, null, null]);
    expect(byLabel["p50"]).toEqual([null, null, 150, 152, 154]);
    lines.forEach((l) => expect(l.points).toHaveLength(5));
  });

  it("notes each point as a return on the money in by then", () => {
    const pct = (f: number) => f.toFixed(2);
    const lines = projectionSeries(data, labels, pct);
    const note = (label: string, index: number, value: number) =>
      lines.find((l) => l.label === label)!.tipNote!(index, value);
    expect(note("a", 1, 120)).toBe("0.20"); // 120 on 100 put in
    expect(note("a", 2, 150)).toBeNull(); // today: no "put in" on this axis
    expect(note("p90", 4, 180)).toBe("0.20"); // 180 on 150 contributed
  });

  it("draws only the fan when there is no past", () => {
    const lines = projectionSeries(
      { ...data, history_dates: [], history_value: [], history_invested: [] },
      labels,
    );
    expect(lines.map((l) => l.label)).toEqual(["p90", "p50", "p10", "c"]);
  });
});

describe("planOffer", () => {
  const plan: ProjectionPlan = {
    currency: "EUR",
    monthly: 200,
    amount: 600,
    every: "quarterly",
    day: 5,
    crypto_share: null,
    years: null,
    goal_amount: null,
    goal_year: null,
  };
  const at = (monthly: number, extra: Partial<Projection> = {}) =>
    ({ base: "EUR", monthly, plan, ...extra }) as Projection;

  it("offers the figure on screen on the plan's own schedule", () => {
    expect(planOffer(at(250))).toEqual({ amount: 750, every: "quarterly", day: 5 });
    expect(
      planOffer(at(250, { plan: { ...plan, monthly: null, every: null, day: null } })),
    ).toEqual({ amount: 250, every: "monthly", day: 1 });
  });

  it("stays quiet when there is nothing to store", () => {
    expect(planOffer(at(200))).toBeNull(); // the plan already says it
    expect(planOffer(at(200.4))).toBeNull(); // the same figure, rounded
    expect(planOffer(at(0))).toBeNull();
    expect(planOffer(at(250, { base: "USD" }))).toBeNull(); // not the plan's money
    expect(planOffer(at(250, { plan: null }))).toBeNull(); // a guest
  });
});

describe("goalOffer", () => {
  const plan: ProjectionPlan = {
    currency: "EUR",
    monthly: null,
    amount: null,
    every: null,
    day: null,
    crypto_share: null,
    years: null,
    goal_amount: 100000,
    goal_year: 2034,
  };
  const at = (target: number | null, end: string, extra: Partial<Projection> = {}) =>
    ({ base: "EUR", target, dates: ["2026-12-31", end], plan, ...extra }) as Projection;

  it("offers the target on screen for the year the fan ends", () => {
    expect(goalOffer(at(150000, "2034-12-31"))).toEqual({ amount: 150000, year: 2034 });
    expect(goalOffer(at(100000, "2031-12-31"))).toEqual({ amount: 100000, year: 2031 });
    expect(
      goalOffer(
        at(5000, "2030-12-31", {
          plan: { ...plan, goal_amount: null, goal_year: null },
        }),
      ),
    ).toEqual({ amount: 5000, year: 2030 });
  });

  it("stays quiet when the plan already says it, or cannot hold it", () => {
    expect(goalOffer(at(100000, "2034-12-31"))).toBeNull();
    expect(goalOffer(at(100000.4, "2034-12-31"))).toBeNull();
    expect(goalOffer(at(null, "2034-12-31"))).toBeNull();
    expect(goalOffer(at(150000, "2034-12-31", { base: "USD" }))).toBeNull();
    expect(goalOffer(at(150000, "2034-12-31", { plan: null }))).toBeNull();
  });
});

describe("oddsLabel", () => {
  const fmt = (fraction: number) => `${Math.round(fraction * 100)} %`;

  it("says the middle plainly", () => {
    expect(oddsLabel(0.64, fmt)).toBe("64 %");
  });

  it("never claims certainty or impossibility from a simulation", () => {
    expect(oddsLabel(1, fmt)).toBe(">99 %");
    expect(oddsLabel(0.997, fmt)).toBe(">99 %");
    expect(oddsLabel(0, fmt)).toBe("<1 %");
    expect(oddsLabel(0.001, fmt)).toBe("<1 %");
  });
});
