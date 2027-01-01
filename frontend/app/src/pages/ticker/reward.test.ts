import { describe, expect, it } from "vitest";

import { withoutRewardTwins } from "../home/Transactions";
import { fillLayer, type Fill } from "./hover";
import { totals } from "./Transactions";

const row = (action: string, amount: number, reward = false) =>
  ({ action, amount, reward, note: "" }) as Parameters<typeof totals>[0][number];

describe("staking rewards", () => {
  it("are their own chart layer, not buys", () => {
    const trade: Fill["trade"] = {
      date: "2026-01-05",
      action: "buy",
      price: 1,
      quantity: 1,
      reward: true,
    };
    expect(fillLayer(trade)).toBe("rewards");
    expect(fillLayer({ ...trade, reward: false })).toBe("buys");
  });

  it("are income once, never money put in", () => {
    const sum = totals([
      row("buy", 100),
      row("buy", 5, true),
      row("dividend", 5, true),
    ]);
    expect([sum.invested, sum.rewards, sum.income]).toEqual([100, 5, 0]);
  });

  it("drop their income row on Home only beside a coin row", () => {
    const on = (date: string, action: string) => ({
      ...row(action, 5, true),
      ticker: "SOL-EUR",
      date,
    });
    const kept = withoutRewardTwins([
      on("2026-01-05", "buy"),
      on("2026-01-05", "dividend"),
      on("2026-01-06", "dividend"),
    ]);
    expect(kept.map((tx) => [tx.date, tx.action])).toEqual([
      ["2026-01-05", "buy"],
      ["2026-01-06", "dividend"],
    ]);
  });
});
