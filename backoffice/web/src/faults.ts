// What broke for an account, in words. Pure, for the tests.

import type { Fault, FaultKind, User } from "./api.ts";
import { num, toDate } from "./format.ts";

const NAMES: Record<FaultKind, [string, string]> = {
  network: ["llamada sin conexión", "llamadas sin conexión"],
  timeout: ["llamada sin respuesta", "llamadas sin respuesta"],
  error: ["error de la página", "errores de la página"],
  freeze: ["bloqueo", "bloqueos"],
};

const KINDS = Object.keys(NAMES) as FaultKind[];

/** A lost call or two is a lift or a tunnel; from here on it was a bad visit. */
export const FAILED_CALLS = 3;

export const faultsSince = (u: User, since: number): Fault[] =>
  (u.faults?.recent ?? []).filter((f) => (toDate(f.ts)?.getTime() ?? 0) > since);

/** Whether these are worth telling: any error or freeze, or several lost calls. */
export const serious = (list: Fault[]): boolean =>
  list.length >= FAILED_CALLS ||
  list.some((f) => f.kind === "error" || f.kind === "freeze");

/** "8 llamadas sin conexión · 1 error de la página". */
export function faultText(count: Partial<Record<FaultKind, number>>): string {
  return KINDS.filter((k) => count[k])
    .map((k) => `${num(count[k]!)} ${NAMES[k][count[k] === 1 ? 0 : 1]}`)
    .join(" · ");
}

export function tally(list: Fault[]): Partial<Record<FaultKind, number>> {
  const out: Partial<Record<FaultKind, number>> = {};
  for (const f of list) out[f.kind] = (out[f.kind] ?? 0) + 1;
  return out;
}

export const broken = (u: User): number =>
  KINDS.reduce((n, k) => n + (u.faults?.[k] ?? 0), 0);

/** Where it broke, the most repeated first. */
export function places(list: Fault[]): { what: string; kind: FaultKind; n: number }[] {
  const by = new Map<string, { what: string; kind: FaultKind; n: number }>();
  for (const f of list) {
    const key = `${f.kind}|${f.what}`;
    const row = by.get(key) ?? { what: f.what, kind: f.kind, n: 0 };
    row.n += 1;
    by.set(key, row);
  }
  return [...by.values()].sort((a, b) => b.n - a.n || a.what.localeCompare(b.what));
}
