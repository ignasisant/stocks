// Which accounts the table shows and in what order. Pure, for the tests.

import type { User } from "./api.ts";
import { daysSince, toDate } from "./format.ts";

export const DORMANT_DAYS = 14;
/** A signup this recent with no book yet is still worth a nudge. */
export const NEW_DAYS = 30;
/** Active this many days in the month, then quiet a week: slipping away. */
export const FADING_ACTIVE = 3;
export const FADING_QUIET = 7;
export const DOWNVOTE_DAYS = 14;

export type Filter = "all" | "attention" | "active7" | "noImport" | "dormant" | "tests";

export const FILTERS: { id: Filter; label: string; hint: string }[] = [
  { id: "all", label: "Todas", hint: "Todas las cuentas reales (sin las de prueba)" },
  {
    id: "attention",
    label: "Atención",
    hint: "Alta reciente sin cartera, uso que se apaga o un 👎 reciente",
  },
  { id: "active7", label: "Activas 7 d", hint: "Usaron la app en los últimos 7 días" },
  { id: "noImport", label: "Sin importar", hint: "Nunca importaron su cartera" },
  {
    id: "dormant",
    label: `Dormidas > ${DORMANT_DAYS} d`,
    hint: `Sin actividad en más de ${DORMANT_DAYS} días`,
  },
  {
    id: "tests",
    label: "Pruebas",
    hint: "Cuentas de prueba o demo (example.com, .test, .eval…): fuera de los totales",
  },
];

export type SortKey =
  | "label"
  | "last_active"
  | "first_seen"
  | "active_days_30"
  | "chats"
  | "tokens"
  | "positions";

export type Sort = { key: SortKey; desc: boolean };

/** Same rule as the collector's: a ledger, a last import or a logged one. */
export const imported = (u: User): boolean =>
  u.book.transactions > 0 || u.import !== null || u.imports.length > 0;

/**
 * Known never to have imported. Without its folder only the logs speak, and
 * they cover the import only when the signup falls inside their window.
 */
export const neverImported = (u: User): boolean =>
  !u.deleted && !u.pseudonym && !imported(u) && (!u.gone || !u.estimated);

export type Reason = {
  id: "noImport" | "fading" | "downvote";
  label: string;
  hint: string;
};

/** Why an account needs a look now; empty when it does not. */
export function reasons(u: User, now = Date.now()): Reason[] {
  if (u.test || u.deleted || u.pseudonym) return [];
  const out: Reason[] = [];
  const age = daysSince(u.first_seen, now);
  if (neverImported(u) && !u.estimated && age <= NEW_DAYS) {
    out.push({
      id: "noImport",
      label: "sin cartera",
      hint: `Alta hace ${age} d y aún sin importar nada`,
    });
  }
  const quiet = daysSince(u.last_active, now);
  if (u.active_days_30 >= FADING_ACTIVE && quiet >= FADING_QUIET && quiet <= 30) {
    out.push({
      id: "fading",
      label: "se apaga",
      hint: `${u.active_days_30} días activos en el mes y ahora ${quiet} d sin entrar`,
    });
  }
  const down = u.ratings.filter(
    (r) => r.vote === "down" && daysSince(r.ts, now) <= DOWNVOTE_DAYS,
  );
  if (down.length) {
    out.push({
      id: "downvote",
      label: "👎 reciente",
      hint: `${down.length} respuesta${down.length === 1 ? "" : "s"} mal valorada${down.length === 1 ? "" : "s"} en ${DOWNVOTE_DAYS} días`,
    });
  }
  return out;
}

export function matches(u: User, filter: Filter, now = Date.now()): boolean {
  if (filter === "tests") return u.test;
  if (u.test) return false;
  switch (filter) {
    case "all":
      return true;
    case "attention":
      return reasons(u, now).length > 0;
    case "active7":
      return u.active_days_7 > 0;
    case "noImport":
      return neverImported(u);
    case "dormant":
      return !u.deleted && !u.pseudonym && daysSince(u.last_active, now) > DORMANT_DAYS;
  }
}

function value(u: User, key: SortKey): number | string {
  switch (key) {
    case "label":
      return u.label.toLowerCase();
    case "last_active":
    case "first_seen":
      return toDate(u[key])?.getTime() ?? -Infinity;
    case "positions":
      return u.book.positions;
    default:
      return u[key];
  }
}

export function visible(
  users: User[],
  filter: Filter,
  query: string,
  sort: Sort,
  now = Date.now(),
): User[] {
  const q = query.trim().toLowerCase();
  const rows = users.filter(
    (u) =>
      matches(u, filter, now) &&
      (!q || u.label.toLowerCase().includes(q) || u.id.toLowerCase().includes(q)),
  );
  const sign = sort.desc ? -1 : 1;
  return rows.sort((a, b) => {
    const x = value(a, sort.key);
    const y = value(b, sort.key);
    if (x < y) return -sign;
    if (x > y) return sign;
    return a.label.localeCompare(b.label);
  });
}

export function counts(users: User[], now = Date.now()): Record<Filter, number> {
  const out = {} as Record<Filter, number>;
  for (const f of FILTERS)
    out[f.id] = users.filter((u) => matches(u, f.id, now)).length;
  return out;
}

const CSV_COLUMNS: [string, (u: User) => string | number | boolean][] = [
  ["email", (u) => u.email || u.label],
  ["id", (u) => u.id],
  ["alta", (u) => u.first_seen],
  ["alta_estimada", (u) => u.estimated],
  ["ultimo_uso", (u) => u.last_active],
  ["dias_activos_30", (u) => u.active_days_30],
  ["dias_activos_7", (u) => u.active_days_7],
  ["preguntas_ia", (u) => u.chats],
  ["tokens", (u) => u.tokens],
  ["usd", (u) => u.usd],
  ["importo", (u) => imported(u)],
  ["broker", (u) => u.import?.broker || u.imports.at(-1)?.broker || ""],
  ["posiciones", (u) => u.book.positions],
  ["movimientos", (u) => u.book.transactions],
  ["utiles", (u) => u.thumbs_up],
  ["no_utiles", (u) => u.thumbs_down],
  ["dispositivos", (u) => u.devices.length],
  ["push", (u) => u.push],
  ["prueba", (u) => u.test],
  ["sin_carpeta", (u) => u.gone],
  ["borrada", (u) => u.deleted],
  ["email_deducido", (u) => u.guessed],
  ["seudonimo", (u) => u.pseudonym],
];

function cell(v: string | number | boolean): string {
  let s = String(v);
  // A spreadsheet runs a cell that starts like a formula.
  if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`;
  return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
}

/** The rows as CSV, one header line first. */
export function toCsv(users: User[]): string {
  const lines = [CSV_COLUMNS.map(([name]) => name).join(",")];
  for (const u of users)
    lines.push(CSV_COLUMNS.map(([, get]) => cell(get(u))).join(","));
  return `${lines.join("\r\n")}\r\n`;
}
