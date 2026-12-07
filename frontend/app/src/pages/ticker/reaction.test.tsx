import { describe, expect, it } from "vitest";
import { figures } from "./Reaction";
import type { ReactionRow } from "./types";

const row = (
  move: number | null,
  kept: number | null,
  beat: boolean | null = true,
): ReactionRow => ({
  date: "2024-01-01",
  surprise_pct: null,
  beat,
  move_pct: move,
  kept_pct: kept,
});

describe("reaction figures", () => {
  it("counts beats only among reports with something to compare", () => {
    const f = figures([row(1, 1, true), row(1, 1, false), row(1, 1, null)]);
    expect([f.beats, f.judged]).toEqual([1, 2]);
  });

  it("averages the size of the move and leaves out a report with none", () => {
    const f = figures([row(4, null), row(-2, null), row(null, null)]);
    expect(f.meanMove).toBe(3);
    expect(f.biggest?.move_pct).toBe(4);
  });

  it("keeps a jump of 2% or more only with its sign and half its size", () => {
    const f = figures([row(10, 6), row(10, 3), row(-8, 2), row(1, 1), row(5, null)]);
    expect([f.kept, f.keptOf]).toEqual([1, 3]);
  });

  it("has no mean for no moves", () => {
    expect(figures([row(null, null)]).meanMove).toBeNull();
  });
});
