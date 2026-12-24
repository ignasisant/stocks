// Every headline figure, computed once: the summary and the tab it leads to
// print the same one.

import type { Snapshot, User } from "./api.ts";
import { big, money, num } from "./format.ts";
import { matches } from "./users.ts";

export type Delta = {
  cur: number | undefined;
  prev: number | undefined;
  /** What the period is compared with: "ayer", "30 d antes"... */
  of: string;
  /** Says what is counted when the measure is not the KPI's own number. */
  what?: string;
  fmt?: (n: number) => string;
};

export type Metric = {
  label: string;
  value: string;
  sub: string;
  delta?: Delta;
  bad?: boolean;
};

export const plural = (n: number, one: string, many: string): string =>
  `${num(n)} ${n === 1 ? one : many}`;

const oneDecimal = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 });

/** Accounts of real people: no tests, no log pseudonyms, none deleted. */
export const people = (users: User[]): User[] =>
  users.filter((u) => !u.test && !u.pseudonym && !u.deleted);

export function metrics(data: Snapshot, now = Date.now()) {
  const t = data.totals;
  const p = t.prev;
  const noLogs = data.logs.status === "error";
  // Truncated logs undercount the oldest days: say "at least".
  const atLeast = data.logs.status === "truncated" ? "≥ " : "";
  const fromLogs = (n: number) => (noLogs ? "—" : `${atLeast}${num(n)}`);
  const before = `${data.days} d antes`;
  // The logs only reach back to their oldest line: a comparison that starts
  // before it has no figures, and must not show a zero.
  const back = (n: number) =>
    new Date(Date.parse(`${data.today}T00:00:00Z`) - n * 864e5)
      .toISOString()
      .slice(0, 10);
  const reach = (n: number) =>
    !noLogs && !!data.logs.oldest && data.logs.oldest.slice(0, 10) <= back(n);
  const lastMonth = reach(2 * data.days - 1) ? p : undefined;
  const logDelta = (d: Delta) => (noLogs ? undefined : d);

  const share = t.accounts ? Math.round((t.imported / t.accounts) * 100) : 0;
  const perActive = (n: number) => (t.mau ? n / t.mau : 0);
  // What "Cuentas" holds, and what it leaves out, so it squares with the table.
  const apart = [
    data.source === "bucket"
      ? t.deleted && plural(t.deleted, "borrada", "borradas")
      : t.accounts !== t.with_files &&
        `${num(t.with_files)} con carpeta en la copia local`,
    t.tests && `${num(t.tests)} de prueba aparte`,
  ].filter(Boolean);

  // Landing views: "—" when the read failed or predates visits, "≥" when cut.
  const visits =
    data.visits && data.visits.status !== "error" ? data.visits : undefined;
  const views = visits?.human;
  const viewsAtLeast = visits?.status === "truncated" ? "≥ " : "";

  const real = people(data.users);
  const attention = data.users.filter((u) => matches(u, "attention", now)).length;
  const never = data.users.filter((u) => matches(u, "noImport", now)).length;
  const up = real.reduce((n, u) => n + u.thumbs_up, 0);
  const down = real.reduce((n, u) => n + u.thumbs_down, 0);
  const notes = real.reduce((n, u) => n + u.feedback.length, 0);

  return {
    noLogs,
    dau: {
      label: "Activas hoy",
      value: fromLogs(t.dau),
      sub: "cuentas con actividad",
      delta: logDelta({ cur: t.dau, prev: reach(1) ? p?.dau : undefined, of: "ayer" }),
    },
    wau: {
      label: "Activas en 7 días",
      value: fromLogs(t.wau),
      sub: "en la semana",
      delta: logDelta({
        cur: t.wau,
        prev: reach(13) ? p?.wau : undefined,
        of: "7 d antes",
      }),
    },
    mau: {
      label: `Activas en ${data.days} días`,
      value: fromLogs(t.mau),
      sub: `de ${num(t.accounts)} cuentas`,
      delta: logDelta({ cur: t.mau, prev: lastMonth?.mau, of: before }),
    },
    accounts: {
      label: "Cuentas",
      value: num(t.accounts),
      sub: apart.length ? apart.join(" · ") : "todas reales",
      delta: { cur: t.accounts, prev: p?.accounts, of: before },
    },
    imported: {
      label: "Con cartera",
      value: num(t.imported),
      sub: `${share} % de las cuentas`,
      delta: {
        cur: t.imported_period,
        prev: lastMonth?.imported,
        of: before,
        what: "importaron en el periodo",
      },
    },
    never: { label: "Sin importar", value: num(never), sub: "nunca lo hicieron" },
    attention: {
      label: "Requieren atención",
      value: num(attention),
      sub: "error al importar, sin cartera, fallos, se apagan o 👎",
    },
    views: {
      label: `Vistas de la landing · ${data.days} d`,
      value: views === undefined ? "—" : `${viewsAtLeast}${num(views)}`,
      sub: visits
        ? `${num(visits.search ?? 0)} desde buscadores · ${num(visits.from_app ?? 0)} desde la app · ${num(visits.automated ?? 0)} automáticas`
        : "sin lectura de los logs",
    },
    signups: {
      label: `Altas · ${data.days} d`,
      value: num(t.new_30d),
      sub: `${num(t.new_7d)} en los últimos 7 días`,
      delta: { cur: t.new_30d, prev: p?.new_30d, of: before },
    },
    conversion: {
      label: "Vista a alta",
      value: views ? `${oneDecimal.format((t.new_30d / views) * 100)} %` : "—",
      sub: "altas por cada 100 vistas",
    },
    chats: {
      label: `Preguntas a la IA · ${data.days} d`,
      value: fromLogs(t.chats),
      sub: noLogs ? "sin logs" : `${big(t.tokens)} tokens`,
      delta: logDelta({ cur: t.chats, prev: lastMonth?.chats, of: before }),
    },
    perActive: {
      label: "IA por cuenta activa",
      value: noLogs || !t.mau ? "—" : oneDecimal.format(perActive(t.chats)),
      sub: noLogs
        ? "sin logs"
        : `preguntas · ${big(Math.round(perActive(t.tokens)))} tokens${
            t.usd > 0 ? ` · ${money(t.usd)} en total` : ""
          }`,
      delta:
        noLogs || !lastMonth?.mau
          ? undefined
          : {
              cur: perActive(t.chats),
              prev: lastMonth.chats / lastMonth.mau,
              of: before,
              fmt: (n: number) => oneDecimal.format(n),
            },
    },
    votes: {
      label: "Respuestas valoradas",
      value: data.feedback_error ? "—" : `👍 ${num(up)} · 👎 ${num(down)}`,
      sub: "desde siempre",
    },
    notes: {
      label: "Mensajes de feedback",
      value: data.feedback_error ? "—" : num(notes),
      sub: "desde siempre",
    },
  } satisfies Record<string, Metric | boolean>;
}
