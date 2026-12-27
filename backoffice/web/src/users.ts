// Which accounts the table shows and in what order. Pure, for the tests.

import type { ImportError, User } from "./api.ts";
import { broken, faultsSince, faultText, serious, tally } from "./faults.ts";
import { age, brokerName, countryName, daysSince, num, toDate } from "./format.ts";

export const DORMANT_DAYS = 14;
/** A signup this recent with no book yet is still worth a nudge. */
export const NEW_DAYS = 30;
/** Active this many days in the month, then quiet a week: slipping away. */
export const FADING_ACTIVE = 3;
export const FADING_QUIET = 7;
export const DOWNVOTE_DAYS = 14;
export const IMPORT_ERROR_DAYS = 14;
export const FAULT_DAYS = 14;

export type Filter =
  "all" | "attention" | "handled" | "active7" | "noImport" | "dormant" | "tests";

export const FILTERS: { id: Filter; label: string; hint: string }[] = [
  { id: "all", label: "Todas", hint: "Todas las cuentas reales (sin las de prueba)" },
  {
    id: "attention",
    label: "Atención",
    hint: "Error al importar, alta reciente sin cartera, fallos de la app, uso que se apaga o un 👎 reciente, y aún sin atender",
  },
  {
    id: "handled",
    label: "Atendidas",
    hint: "Las que marcaste como atendidas, y si han vuelto desde entonces",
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

/** A book with no statement behind it: told to the chat, or typed in. */
export const typedIn = (u: User): boolean =>
  u.book.transactions > 0 &&
  (u.import === null || u.import.broker === "manual") &&
  u.imports.every((i) => i.broker === "manual");

/**
 * Known never to have imported. Without its folder only the logs speak, and
 * they cover the import only when the signup falls inside their window.
 */
export const neverImported = (u: User): boolean =>
  !u.deleted && !u.pseudonym && !imported(u) && (!u.gone || !u.estimated);

export type Reason = {
  id: "importError" | "noImport" | "faults" | "fading" | "downvote";
  label: string;
  hint: string;
  /** When it came up: marking the account later than this settles it. */
  at: string;
};

const time = (at: string | undefined) => toDate(at)?.getTime() ?? 0;

export const handledAt = (u: User): string => u.followup?.handled ?? "";

/** Used the app after it was looked after. */
export const cameBack = (u: User): boolean =>
  !!handledAt(u) && time(u.last_active) > time(handledAt(u));

/** What the failed read left, in words: "leyó 1.467 filas · 186 con avisos". */
export function importErrorText(e: ImportError): string {
  return [
    e.imported ? `leyó ${num(e.imported)} filas` : "no leyó ninguna fila",
    e.flagged && `${num(e.flagged)} con avisos`,
    e.rejected && `${num(e.rejected)} rechazadas`,
    e.skipped && `${num(e.skipped)} omitidas`,
    e.broker === "llm" && "leído con IA: ningún importador lo reconoció",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Why an account needs a look now: what came up since it was last looked after. */
export const reasons = (u: User, now = Date.now()): Reason[] =>
  allReasons(u, now).filter((r) => time(r.at) > time(handledAt(u)));

/** The same, settled ones too. */
export function allReasons(u: User, now = Date.now()): Reason[] {
  if (u.test || u.deleted || u.pseudonym) return [];
  const out: Reason[] = [];
  const age = daysSince(u.first_seen, now);
  const failed = u.import_error;
  if (failed && daysSince(failed.ts, now) <= IMPORT_ERROR_DAYS) {
    out.push({
      id: "importError",
      label: "error importación",
      hint: `Último archivo: ${importErrorText(failed)}`,
      at: failed.ts,
    });
  } else if (neverImported(u) && !u.estimated && age <= NEW_DAYS) {
    out.push({
      id: "noImport",
      label: "sin cartera",
      hint: `Alta hace ${age} d y aún sin importar nada`,
      at: u.first_seen,
    });
  }
  // The owner's own failures are mostly their tests: Salud lists them.
  const lately = u.id === "owner" ? [] : faultsSince(u, now - FAULT_DAYS * 864e5);
  if (serious(lately)) {
    out.push({
      id: "faults",
      label: "fallos de la app",
      hint: `${faultText(tally(lately))} en ${FAULT_DAYS} días`,
      at: lately[0]!.ts,
    });
  }
  const quiet = daysSince(u.last_active, now);
  if (u.active_days_30 >= FADING_ACTIVE && quiet >= FADING_QUIET && quiet <= 30) {
    out.push({
      id: "fading",
      label: "se apaga",
      hint: `${u.active_days_30} días activos en el mes y ahora ${quiet} d sin entrar`,
      at: u.last_active,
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
      at: down.reduce((a, r) => (time(r.ts) > time(a) ? r.ts : a), ""),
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
    case "handled":
      return handledAt(u) !== "";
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

const plain = (s: string) => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

/** What the search looks in: who the account is, and what it brought. */
const words = (u: User): string =>
  plain(
    [
      u.label,
      u.id,
      u.name,
      u.country && countryName(u.country),
      u.import && brokerName(u.import.broker),
      ...u.imports.map((i) => brokerName(i.broker)),
      ...u.book.tickers,
      u.followup?.note,
    ]
      .filter(Boolean)
      .join("\n"),
  );

export function visible(
  users: User[],
  filter: Filter,
  query: string,
  sort: Sort,
  now = Date.now(),
): User[] {
  const q = plain(query.trim());
  const rows = users.filter(
    (u) => matches(u, filter, now) && (!q || words(u).includes(q)),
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

/** The browser and system it was last seen on; "" when none is signed in. */
export const mainDevice = (u: User): string =>
  u.devices.find((d) => d.device)?.device ?? "";

/** Visits per screen over the real accounts, the most visited first. */
export function sectionTotals(
  users: User[],
): { page: string; visits: number; accounts: number }[] {
  const by = new Map<string, { page: string; visits: number; accounts: number }>();
  for (const u of users) {
    if (u.test) continue;
    for (const [page, visits] of Object.entries(u.pages)) {
      const row = by.get(page) ?? { page, visits: 0, accounts: 0 };
      row.visits += visits;
      row.accounts += 1;
      by.set(page, row);
    }
  }
  return [...by.values()].sort((a, b) => b.visits - a.visits);
}

const CSV_COLUMNS: [string, (u: User) => string | number | boolean][] = [
  ["email", (u) => u.email || u.label],
  ["id", (u) => u.id],
  ["nombre", (u) => u.name],
  ["nacimiento", (u) => u.birth],
  ["edad", (u) => age(u.birth) ?? ""],
  ["pais", (u) => u.country && countryName(u.country)],
  ["pais_deducido", (u) => u.country_from === "zone"],
  ["idioma", (u) => u.language],
  ["moneda", (u) => u.currency],
  ["dispositivo", (u) => mainDevice(u)],
  ["nos_conocio_por", (u) => u.heard],
  ["alta", (u) => u.first_seen],
  ["alta_estimada", (u) => u.estimated],
  ["ultimo_uso", (u) => u.last_active],
  ["dias_activos_30", (u) => u.active_days_30],
  ["dias_activos_7", (u) => u.active_days_7],
  ["preguntas_ia", (u) => u.chats],
  ["tokens", (u) => u.tokens],
  ["usd", (u) => u.usd],
  ["importo", (u) => imported(u)],
  ["error_importacion", (u) => u.import_error?.ts ?? ""],
  ["broker", (u) => u.import?.broker || u.imports.at(-1)?.broker || ""],
  ["posiciones", (u) => u.book.positions],
  ["movimientos", (u) => u.book.transactions],
  ["utiles", (u) => u.thumbs_up],
  ["no_utiles", (u) => u.thumbs_down],
  ["dispositivos", (u) => u.devices.length],
  ["push", (u) => u.push],
  ["fallos", (u) => (u.faults ? broken(u) : "")],
  ["atendida", (u) => handledAt(u)],
  ["nota", (u) => u.followup?.note ?? ""],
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
