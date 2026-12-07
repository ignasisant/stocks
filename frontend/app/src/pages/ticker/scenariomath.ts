/**
 * Three cases around the DCF's own inputs, and the growth the price implies.
 *
 * Built on `valuePerShare` (mirrored from the Python), so every figure here is
 * the DCF card's arithmetic with different inputs: nothing new is estimated.
 */

import { valuePerShare } from "./dcfmath";
import type { Dcf } from "./types";

/** How far bear and bull move the explicit growth, and the discount rate. */
export const GROWTH_STEP = 0.05;
export const WACC_STEP = 0.01;
const GROWTH_FLOOR = -0.15;

export type Scenario = {
  kind: "bear" | "base" | "bull";
  growth: number;
  wacc: number;
  value: number | null;
  upside: number | null;
};

type Inputs = {
  fcf: number;
  net_debt: number;
  shares: number;
  growth: number;
  wacc: number;
  terminal: number;
  price: number | null;
};

/** The DCF's inputs when it valued the name, else null. */
export function inputsOf(dcf: Dcf | null | undefined): Inputs | null {
  if (!dcf || dcf.reason || dcf.value === null) return null;
  if (dcf.fcf === null || dcf.net_debt === null || dcf.shares === null) return null;
  return {
    fcf: dcf.fcf,
    net_debt: dcf.net_debt,
    shares: dcf.shares,
    growth: dcf.growth ?? 0,
    wacc: dcf.wacc,
    terminal: dcf.terminal,
    price: dcf.price,
  };
}

export function scenarios(i: Inputs): Scenario[] {
  const cases: [Scenario["kind"], number, number][] = [
    ["bear", Math.max(i.growth - GROWTH_STEP, GROWTH_FLOOR), i.wacc + WACC_STEP],
    ["base", i.growth, i.wacc],
    ["bull", i.growth + GROWTH_STEP, i.wacc - WACC_STEP],
  ];
  return cases.map(([kind, growth, wacc]) => {
    const value = valuePerShare(i.fcf, growth, wacc, i.terminal, i.net_debt, i.shares);
    return {
      kind,
      growth,
      wacc,
      value,
      upside: value !== null && i.price ? value / i.price - 1 : null,
    };
  });
}

/**
 * The yearly free-cash-flow growth, five years out, at which the DCF equals
 * the price (base WACC and terminal). Bisection: value rises with growth.
 * Null when the price sits outside what -15 % to +60 % can reach.
 */
export function impliedGrowth(i: Inputs): number | null {
  if (!i.price) return null;
  const at = (g: number) =>
    valuePerShare(i.fcf, g, i.wacc, i.terminal, i.net_debt, i.shares);
  let lo = GROWTH_FLOOR;
  let hi = 0.6;
  const vLo = at(lo);
  const vHi = at(hi);
  if (vLo === null || vHi === null || i.price < vLo || i.price > vHi) return null;
  for (let n = 0; n < 60; n++) {
    const mid = (lo + hi) / 2;
    const v = at(mid);
    if (v === null) return null;
    if (v < i.price) lo = mid;
    else hi = mid;
  }
  return (lo + hi) / 2;
}
