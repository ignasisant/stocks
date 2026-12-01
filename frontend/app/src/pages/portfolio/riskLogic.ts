import type { Risk } from "./api";

/** The `n` heaviest names and the correlations among them only. */
export function largest(data: Risk, n: number): Risk {
  const keep = Object.entries(data.weights)
    .sort(([, a], [, b]) => b - a)
    .slice(0, n)
    .map(([name]) => name);
  const set = new Set(keep);
  const pick = <T>(record: Record<string, T>) =>
    Object.fromEntries(Object.entries(record).filter(([name]) => set.has(name)));
  return {
    ...data,
    weights: pick(data.weights),
    names: pick(data.names),
    correlation: Object.fromEntries(
      Object.entries(data.correlation)
        .filter(([name]) => set.has(name))
        .map(([name, row]) => [name, pick(row)]),
    ),
  };
}
