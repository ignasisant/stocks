/**
 * One way to print a number, for every screen that has no `lang` in hand.
 *
 * The account's language is published once, by `Translations`, and read here:
 * a price on the ticker page, a cohort metric on the sector page and a mover on
 * Home are spelled by the same Intl rules ("1.234,56" in Spanish, "1,234.56"
 * in English), never by a hardcoded C locale. Grouping is always on: es-ES
 * Intl leaves four-digit numbers bare ("9411") and groups five ("27.246"),
 * which reads as two conventions in one table.
 */

let current = "en";

/** Set by `Translations` as the catalog's language changes. */
export function setNumberLang(lang: string): void {
  current = lang || "en";
}

export function numberLang(): string {
  return current;
}

const cache = new Map<string, Intl.NumberFormat>();

/** An `Intl.NumberFormat` with grouping forced on, cached per shape. */
export function formatter(
  lang: string,
  options: Intl.NumberFormatOptions,
): Intl.NumberFormat {
  const key = `${lang}|${JSON.stringify(options)}`;
  let format = cache.get(key);
  if (!format) {
    format = new Intl.NumberFormat(lang, {
      ...options,
      useGrouping: "always",
    } as unknown as Intl.NumberFormatOptions);
    cache.set(key, format);
  }
  return format;
}

/** `value` to a fixed number of decimals, grouped, in the account's language. */
export function num(value: number, digits = 2, lang = current): string {
  return formatter(lang, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

/**
 * Whether `text` may stand in a number field while it is typed: digits and one
 * decimal mark, comma or point ("26,51" as a Spanish reader writes it). A
 * letter never gets as far as the draft.
 */
export const numeric = (text: string) => /^\d*(?:[.,]\d*)?$/.test(text);

/** A typed amount as a number, comma or point as the decimal mark; NaN if not one. */
export function amount(text: string): number {
  const clean = text.trim().replace(",", ".");
  return clean === "" || clean === "." || !numeric(clean) ? Number.NaN : Number(clean);
}

/** The language's own decimal mark: "," in Spanish and Italian, "." in English. */
export function decimalMark(lang = current): string {
  return (
    formatter(lang, { minimumFractionDigits: 1 })
      .formatToParts(1.5)
      .find((part) => part.type === "decimal")?.value ?? "."
  );
}

/**
 * `value` as a reader would type it: no grouping, their mark, and never an
 * exponent. Ten decimals, the most a ledger row keeps: a sale of "all" rounded
 * any shorter can be more than is held, and is refused.
 */
export function typed(value: number, digits = 10, lang = current): string {
  // `toFixed` spells out the binary error of a large one: 1234567.8899999999.
  const short = String(value);
  const fits = /^\d+(?:\.(\d+))?$/.exec(short);
  const plain =
    fits && (fits[1] ?? "").length <= digits ? short : value.toFixed(digits);
  const [whole, part = ""] = plain.split(".");
  const kept = part.replace(/0+$/, "");
  return kept ? whole + decimalMark(lang) + kept : whole!;
}

/** A price to type: cents, or four figures of one under a unit of money. */
export const typedPrice = (value: number) =>
  value < 1 ? typed(Number(value.toPrecision(4))) : typed(value, 2);
