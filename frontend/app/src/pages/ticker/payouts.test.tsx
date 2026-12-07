import { describe, expect, it } from "vitest";
import { payoutTone } from "./Dividend";
import { moveOf } from "./BigHolders";
import type { Holder13F } from "./types";
import { nextAbove, sideOf, verdict } from "./Levels";

const holder = (
  change: number | null,
  status: Holder13F["status"] = null,
): Holder13F => ({
  name: "Fund",
  pct_held: 1,
  change_pct: change,
  shares: null,
  value: null,
  status,
});

describe("dividend payout", () => {
  it("warns only above 100% of earnings", () => {
    expect([
      payoutTone(99),
      payoutTone(100),
      payoutTone(140),
      payoutTone(null),
    ]).toEqual([null, null, "warn", null]);
  });
});

describe("big holder move", () => {
  it("reads a change under 2% as held", () => {
    expect([moveOf(holder(1.9)), moveOf(holder(-1.9)), moveOf(holder(null))]).toEqual([
      "held",
      "held",
      "held",
    ]);
  });

  it("reads 2% or more as adding or cutting", () => {
    expect([moveOf(holder(2)), moveOf(holder(-2))]).toEqual(["added", "cut"]);
  });

  it("trusts the filing's new and sold-out over the percentage", () => {
    expect([moveOf(holder(null, "new")), moveOf(holder(-100, "sold_out"))]).toEqual([
      "new",
      "sold_out",
    ]);
  });
});

describe("insider aftermath", () => {
  it("tallies and tones", async () => {
    const { tally, toneOf } = await import("./Aftermath");
    const row = (right: boolean | null) => ({
      date: "2026-01-02",
      insider: "A",
      role: "CEO",
      side: "buy" as const,
      value: 1,
      move_pct: 1,
      early_pct: null,
      right,
    });
    expect([tally(4, 33), tally(0, 0)]).toEqual(["4/33", "—"]);
    expect([toneOf(row(true)), toneOf(row(false)), toneOf(row(null))]).toEqual([
      "tk-is-up",
      "tk-is-down",
      "tk-is-gray",
    ]);
  });
});

describe("about site label", () => {
  it("drops scheme, www and slash", async () => {
    const { siteLabel } = await import("./About");
    expect(siteLabel("https://www.coca-colacompany.com/")).toBe("coca-colacompany.com");
  });
});

describe("downside step label", () => {
  it("names a fall, the low and a rule", async () => {
    const { stepLabel } = await import("./Downside");
    const step = (
      kind: "fall" | "low" | "rule",
      rule: string | null,
      level: number | null,
      drop: number,
    ) => ({
      kind,
      price: 1,
      drop_pct: drop,
      loss: -1,
      rule,
      level,
    });
    expect(stepLabel(step("fall", null, null, -20)).key).toBe("ticker.downside_fall");
    expect(stepLabel(step("low", null, null, -22)).key).toBe("ticker.downside_low");
    expect(stepLabel(step("rule", "drawdown_high", 33, -19)).key).toBe(
      "ticker.downside_rule_drawdown_high",
    );
  });
});

describe("levels", () => {
  const lv = (kind: string, dist_pct: number) =>
    ({ kind, price: 100 + dist_pct, dist_pct, day: null }) as never;
  const ck = (ok: boolean) => ({ kind: "golden", ok, a: 1, b: 1 }) as never;

  it("puts a level on the side of the price it sits", () => {
    expect(sideOf(lv("sma50", 3))).toBe("resistance");
    expect(sideOf(lv("low_52w", -12))).toBe("support");
  });

  it("names the nearest level above, none when the price is on top", () => {
    expect(
      nextAbove([lv("high_52w", 20), lv("sma20", 3), lv("sma200", -4)])?.kind,
    ).toBe("sma20");
    expect(nextAbove([lv("sma200", -4)])).toBeNull();
  });

  it("reads the checks as up, down or mixed", () => {
    expect(verdict([ck(true), ck(true), ck(true), ck(true), ck(false)]).key).toBe("up");
    expect(verdict([ck(false), ck(false), ck(false), ck(false), ck(true)]).key).toBe(
      "down",
    );
    expect(verdict([ck(true), ck(true), ck(false), ck(false), ck(true)]).key).toBe(
      "mixed",
    );
  });
});

describe("targetChange", () => {
  it("is the target's move over `back` months, null without the history", async () => {
    const { targetChange } = await import("./TargetHistory");
    const m = (target: number) => ({ day: "2026-01-31", target, price: 1, firms: 5 });
    expect(targetChange([m(100), m(110), m(120)], 2)).toBeCloseTo(20);
    expect(targetChange([m(100)], 3)).toBeNull();
  });
});

describe("itemKeys", () => {
  it("drops the exhibits item and makes i18n-safe keys", async () => {
    const { itemKeys } = await import("./NewsFeed");
    expect(itemKeys(["2.02", "9.01", "5.02"])).toEqual(["2_02", "5_02"]);
  });
});
