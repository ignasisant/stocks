// The detail's "recent activity": one block per day, repeats folded. Pure.

import type { TimelineEvent } from "./api.ts";
import { toDate } from "./format.ts";

export const EVENTS: Record<string, string> = {
  "auth.signup": "Se da de alta",
  "auth.login": "Inicia sesión",
  "session.start": "Abre sesión",
  "app.launch": "Abre la app",
  "chat.answered": "Pregunta a la IA",
  "import.committed": "Importa cartera",
  feedback: "Envía feedback",
  "chat.rated": "Valora una respuesta",
  "share.created": "Comparte una respuesta",
  "push.opened": "Abre una notificación",
  "mcp.tool": "Usa el conector MCP",
};

const VOTES: Record<string, string> = { up: "👍", down: "👎" };

/** One line: an event, how many times in a row, from when to when, where. */
export type Entry = {
  event: string;
  label: string;
  count: number;
  first: string;
  last: string;
  details: string[];
};

export type DayGroup = { day: string; title: string; entries: Entry[] };

const localDay = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

const dayTitle = new Intl.DateTimeFormat("es-ES", {
  weekday: "long",
  day: "numeric",
  month: "short",
});

function details(e: TimelineEvent, sections: Record<string, string>): string[] {
  return [
    e.broker,
    e.kind,
    e.vote && (VOTES[e.vote] ?? e.vote),
    e.device,
    e.page && (sections[e.page] ?? e.page),
  ].filter((x): x is string => Boolean(x));
}

/** Newest-first events into days, each day's consecutive repeats folded. */
export function groupTimeline(
  events: TimelineEvent[],
  sections: Record<string, string>,
  now = Date.now(),
): DayGroup[] {
  const today = localDay(new Date(now));
  const yesterday = localDay(new Date(now - 86_400_000));
  const groups: DayGroup[] = [];
  for (const e of events) {
    const d = toDate(e.ts);
    if (!d) continue;
    const key = localDay(d);
    let g = groups.at(-1);
    if (!g || g.day !== key) {
      const title =
        key === today ? "Hoy" : key === yesterday ? "Ayer" : dayTitle.format(d);
      g = {
        day: key,
        title: title.charAt(0).toUpperCase() + title.slice(1),
        entries: [],
      };
      groups.push(g);
    }
    const last = g.entries.at(-1);
    const more = details(e, sections);
    if (last && last.event === e.event) {
      last.count += 1;
      last.first = e.ts;
      for (const x of more) if (!last.details.includes(x)) last.details.push(x);
    } else {
      g.entries.push({
        event: e.event,
        label: EVENTS[e.event] ?? e.event,
        count: 1,
        first: e.ts,
        last: e.ts,
        details: more,
      });
    }
  }
  return groups;
}
