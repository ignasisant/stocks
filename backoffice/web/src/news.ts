// What happened since the owner last read the news, one line per account. Pure.

import type { Snapshot, User } from "./api.ts";
import { faultsSince, faultText, serious, tally } from "./faults.ts";
import { brokerName, toDate } from "./format.ts";
import { people } from "./metrics.ts";
import { cameBack } from "./users.ts";

/** What is told before the news were ever marked as read. */
export const FIRST_DAYS = 7;

export type Item = { at: string; text: string; tone?: "up" | "warn" | "down" };
export type News = { user: User; at: string; items: Item[] };

const time = (at: string) => toDate(at)?.getTime() ?? 0;

export const newsSince = (data: Snapshot, now: number): number =>
  data.seen ? time(data.seen) : now - FIRST_DAYS * 864e5;

const clip = (s: string) => (s.length > 90 ? `${s.slice(0, 89).trimEnd()}…` : s);

function items(u: User, since: number): Item[] {
  const out: Item[] = [];
  const add = (at: string, text: string, tone?: Item["tone"]) => {
    if (time(at) > since) out.push({ at, text, tone });
  };
  if (!u.estimated) add(u.first_seen, "Alta", "up");
  const files = u.imports.filter((i) => i.broker !== "manual" && time(i.ts) > since);
  const last = files.at(-1);
  if (last) {
    const from = [
      ...new Set(files.map((i) => brokerName(i.broker)).filter(Boolean)),
    ].join(", ");
    const what = files.length === 1 ? "Importó" : `Importó ${files.length} archivos`;
    add(last.ts, from ? `${what} (${from})` : what, "up");
  }
  const typed = u.imports.filter((i) => i.broker === "manual").at(-1);
  if (typed) add(typed.ts, "Escribió posiciones", "up");
  if (u.import_error) add(u.import_error.ts, "Error al importar", "down");
  const lost = faultsSince(u, since);
  if (serious(lost)) add(lost[0]!.ts, faultText(tally(lost)), "warn");
  for (const n of u.feedback) if (n.text) add(n.ts, `Escribió: «${clip(n.text)}»`);
  for (const r of u.ratings)
    if (r.vote === "down")
      add(
        r.ts,
        r.question ? `👎 a «${clip(r.question)}»` : "👎 a una respuesta",
        "warn",
      );
  if (cameBack(u)) add(u.last_active, "Volvió tras atenderla", "up");
  return out.sort((a, b) => time(b.at) - time(a.at));
}

/** Newest first; the owner's own doings are no news. */
export function news(users: User[], since: number): News[] {
  return people(users)
    .filter((u) => u.id !== "owner")
    .map((user) => {
      const list = items(user, since);
      return { user, at: list[0]?.at ?? "", items: list };
    })
    .filter((n) => n.items.length > 0)
    .sort((a, b) => time(b.at) - time(a.at));
}
