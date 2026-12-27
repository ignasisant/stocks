/**
 * The ledger's vocabulary, in the reader's language.
 *
 * A transaction is stored in one vocabulary and one only — English column
 * names (`quantity`, `fee`) and canonical verbs (`buy`, `split`) — and nothing
 * here changes that. The import preview is simply the one screen where a
 * reader meets those words, so they are translated on the way to the table and
 * nowhere else. This mirrors `stocks/web/tx_text.py`, down to translating the
 * `action` parameter inside a validation issue.
 */

import { known, useLang, useT } from "../../shell/i18n";
import type { Issue, Row } from "./api";
import { formatter } from "../../shell/numbers";

export function useVocabulary() {
  const t = useT();
  const lang = useLang();

  /** "buy" -> "compra". An unknown verb passes through unchanged. */
  const action = (verb: string) => {
    const key = `import.action_${verb}`;
    return t.has(key) ? t(key) : verb;
  };

  /** A column's header text, or its raw name when nobody has named it. */
  const column = (name: string) => {
    const key = `import.col_${name}`;
    return t.has(key) ? t(key) : name;
  };

  /**
   * One validation issue, translated.
   *
   * The API sends `key` and `params` precisely so a client with a catalog does
   * not have to ship the English `message` — which is the fallback, and only
   * for a key this catalog has never heard of.
   */
  const issue = (found: Issue) => {
    const params: Record<string, string | number> = { ...found.params };
    const verb = params.action;
    if (typeof verb === "string") params.action = action(verb);
    const text = t(found.key, params);
    return text === found.key ? found.message : text;
  };

  const issues = (list: Issue[]) => list.map(issue).join("; ");

  const num = (value: number, places: number) =>
    formatter(lang, {
      minimumFractionDigits: places,
      maximumFractionDigits: places,
    }).format(value);

  /** What the reader writes between units and cents. */
  const mark = formatter(lang, { minimumFractionDigits: 1 }).format(1.5).charAt(1);

  /** A fraction as a signed percentage, one place: 0.1234 -> "+12,3 %". */
  const pct = (value: number) =>
    formatter(lang, {
      style: "percent",
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
      signDisplay: "exceptZero",
    }).format(value);

  /**
   * A sentence about `n` things, `n` printed the way the page prints counts.
   *
   * Spanish bends for one ("1 fila", "2 filas") where the `(s)` the older keys
   * carry reads as a form nobody fills in, so a key can ship a `_one` twin and
   * this picks it, asking `t.has` so a key with no twin is not reported as
   * missing. A key without one reads the same either way.
   */
  const tn = (key: string, n: number, params: Record<string, string | number> = {}) => {
    const one = `${key}_one`;
    const pick = n === 1 && t.has(one) ? one : key;
    return t(pick, { ...params, n: num(n, 0) });
  };

  /**
   * An amount in whole units of `currency`, as the Portfolio tiles print it.
   * A code `Intl` rejects prints beside the number rather than throwing inside
   * render, which would blank the page.
   */
  const money = (value: number, currency: string) => {
    const shape = { minimumFractionDigits: 0, maximumFractionDigits: 0 };
    try {
      return formatter(lang, {
        style: "currency",
        currency,
        ...shape,
      }).format(value);
    } catch {
      return `${formatter(lang, shape).format(value)} ${currency}`;
    }
  };

  /** A share's price or a payment, to the cent and no further than it needs. */
  const price = (value: number, currency: string) => {
    const shape = {
      minimumFractionDigits: 2,
      maximumFractionDigits: Math.abs(value) < 10 ? 4 : 2,
    };
    try {
      return formatter(lang, { style: "currency", currency, ...shape }).format(value);
    } catch {
      return `${formatter(lang, shape).format(value)} ${currency}`;
    }
  };

  /** Shares, with only the decimals they have: "5", "0,1234". */
  const shares = (value: number) =>
    formatter(lang, { minimumFractionDigits: 0, maximumFractionDigits: 6 }).format(
      value,
    );

  /** One row in words: "Buy 5 at $234.40", "Dividend · $4.34". */
  const said = (row: Pick<Row, "action" | "quantity" | "price" | "currency">) => {
    const verb = action(row.action);
    const name = verb.charAt(0).toUpperCase() + verb.slice(1);
    const at = price(row.price, row.currency);
    if (row.quantity > 0 && row.price > 0 && row.action !== "dividend")
      return t("import.rv_row_at", {
        action: name,
        n: shares(row.quantity),
        price: at,
      });
    if (row.action === "split")
      return t("import.rv_row_n", { action: name, n: shares(row.quantity) });
    if (row.price > 0) return t("import.rv_row_n", { action: name, n: at });
    return t("import.rv_row_n", { action: name, n: shares(row.quantity) });
  };

  /** An ISO instant as the page has always printed it: `2026-09-18 14:03 UTC`. */
  const when = (iso: string) => {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return iso;
    const pad = (n: number) => String(n).padStart(2, "0");
    return (
      `${at.getUTCFullYear()}-${pad(at.getUTCMonth() + 1)}-${pad(at.getUTCDate())} ` +
      `${pad(at.getUTCHours())}:${pad(at.getUTCMinutes())} UTC`
    );
  };

  return {
    action,
    column,
    issue,
    issues,
    money,
    num,
    pct,
    price,
    mark,
    said,
    shares,
    tn,
    when,
  };
}

/** The platform's "where to find the export" line, in the reader's language.
 *  The server's own hint is English; a platform with no catalog entry keeps it. */
export function platformHint(
  t: (key: string, vars?: Record<string, string | number>) => string,
  platform: { key: string; hint: string },
): string {
  const key = `import.hint_${platform.key}`;
  return known(t, key) ? t(key) : platform.hint;
}

/** The platform's name, in the reader's language where it is not a brand. */
export function platformLabel(
  t: (key: string, vars?: Record<string, string | number>) => string,
  platform: { key: string; label: string },
): string {
  const key = `import.platform_${platform.key}`;
  return known(t, key) ? t(key) : platform.label;
}
