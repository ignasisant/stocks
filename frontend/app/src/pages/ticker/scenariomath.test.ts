import { describe, expect, it } from "vitest";
import { valuePerShare } from "./dcfmath";
import { impliedGrowth, scenarios } from "./scenariomath";

const base = {
  fcf: 100,
  net_debt: 200,
  shares: 50,
  growth: 0.08,
  wacc: 0.09,
  terminal: 0.025,
  price: null as number | null,
};

describe("scenarios", () => {
  it("orders bear < base < bull and base is the DCF's own value", () => {
    const [bear, mid, bull] = scenarios(base);
    expect(mid?.value).toBeCloseTo(
      valuePerShare(100, 0.08, 0.09, 0.025, 200, 50) as number,
    );
    expect(bear?.value as number).toBeLessThan(mid?.value as number);
    expect(mid?.value as number).toBeLessThan(bull?.value as number);
  });
  it("implied growth reproduces the price it was solved from", () => {
    const price = valuePerShare(100, 0.12, 0.09, 0.025, 200, 50) as number;
    expect(impliedGrowth({ ...base, price })).toBeCloseTo(0.12, 4);
  });
  it("is null when the price is out of reach", () => {
    expect(impliedGrowth({ ...base, price: 1e9 })).toBeNull();
    expect(impliedGrowth({ ...base, price: null })).toBeNull();
  });
});
