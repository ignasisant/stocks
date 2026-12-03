// How the page prints numbers, days and "how long ago".

const DAY_MS = 86_400_000;

const integer = new Intl.NumberFormat("es-ES");
const compact = new Intl.NumberFormat("es-ES", {
  notation: "compact",
  maximumFractionDigits: 1,
});
const usd = new Intl.NumberFormat("es-ES", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 2,
});
const dayFmt = new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "short" });
const dayYearFmt = new Intl.DateTimeFormat("es-ES", {
  day: "numeric",
  month: "short",
  year: "numeric",
});
const fullFmt = new Intl.DateTimeFormat("es-ES", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

export const num = (n: number): string => integer.format(n);
export const big = (n: number): string => (n < 10_000 ? num(n) : compact.format(n));
export const money = (n: number): string => usd.format(n);

/** A timestamp, a bare "YYYY-MM-DD" day or epoch seconds, as a Date. */
export function toDate(at: string | number | null | undefined): Date | null {
  if (at === null || at === undefined || at === "") return null;
  if (typeof at === "number") return new Date(at * 1000);
  const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(at) ? `${at}T12:00:00` : at);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** "ahora", "hace 5 min", "hace 3 h", "ayer", "hace 12 d", "hace 3 meses". */
export function ago(at: string | number | null | undefined, now = Date.now()): string {
  const d = toDate(at);
  if (!d) return "—";
  const s = Math.max(0, (now - d.getTime()) / 1000);
  if (s < 60) return "ahora";
  if (s < 3600) return `hace ${Math.floor(s / 60)} min`;
  if (s < 86_400) return `hace ${Math.floor(s / 3600)} h`;
  const days = Math.floor(s / 86_400);
  if (days === 1) return "ayer";
  if (days < 60) return `hace ${days} d`;
  return `hace ${Math.floor(days / 30)} meses`;
}

/** Whole days since `at`; Infinity when there is no date. */
export function daysSince(at: string | number | null | undefined, now = Date.now()) {
  const d = toDate(at);
  return d ? Math.floor((now - d.getTime()) / DAY_MS) : Infinity;
}

export function day(at: string | number | null | undefined, now = Date.now()): string {
  const d = toDate(at);
  if (!d) return "—";
  return (d.getFullYear() === new Date(now).getFullYear() ? dayFmt : dayYearFmt).format(
    d,
  );
}

export function full(at: string | number | null | undefined): string {
  const d = toDate(at);
  return d ? fullFmt.format(d) : "";
}

/** The `days` calendar days ending on `today`, oldest first, as "YYYY-MM-DD". */
export function lastDays(today: string, days: number): string[] {
  const end = new Date(`${today}T12:00:00Z`).getTime();
  return Array.from({ length: days }, (_, i) =>
    new Date(end - (days - 1 - i) * DAY_MS).toISOString().slice(0, 10),
  );
}
