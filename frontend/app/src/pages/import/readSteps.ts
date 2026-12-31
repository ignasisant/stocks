/**
 * What the wait for a preview is made of, and how full its bar is.
 *
 * The server says which step it is on (`GET /import/progress`); what goes
 * before it answers is the upload. The steps weigh what they take in practice:
 * the check by the assistant is most of a slow read.
 */

export type ReadStep = "upload" | "read" | "check" | "companies" | "prices" | "totals";

export type Reading = {
  step: ReadStep;
  done: number;
  total: number;
  /** Seconds on this step. */
  spent: number;
  /** Seconds it took last time; null when unknown. */
  expected: number | null;
  /** Movements found so far, and whose statement it is. */
  rows: number;
  source: string;
};

export const BEFORE: Reading = {
  step: "upload",
  done: 0,
  total: 0,
  spent: 0,
  expected: null,
  rows: 0,
  source: "",
};

/** Each step's part of the bar, and the seconds it usually takes. */
const WEIGHT: Record<ReadStep, { part: number; usual: number }> = {
  upload: { part: 0.05, usual: 1 },
  read: { part: 0.15, usual: 3 },
  check: { part: 0.4, usual: 20 },
  companies: { part: 0.25, usual: 5 },
  prices: { part: 0.1, usual: 2 },
  totals: { part: 0.05, usual: 2 },
};

export const STEPS = Object.keys(WEIGHT) as ReadStep[];

export const reached = (step: ReadStep, at: ReadStep) =>
  STEPS.indexOf(step) - STEPS.indexOf(at);

/** 0–1. A step is never full before the next one starts, whatever it counts:
 *  a time against the last one is a guess. */
export function shareOf(reading: Reading): number {
  const before = STEPS.slice(0, STEPS.indexOf(reading.step)).reduce(
    (sum, step) => sum + WEIGHT[step].part,
    0,
  );
  const { part, usual } = WEIGHT[reading.step];
  const timed = reading.spent / Math.max(reading.expected ?? usual, 0.5);
  const counted = reading.total > 0 ? reading.done / reading.total : 0;
  return before + part * Math.min(0.95, Math.max(timed, counted));
}
