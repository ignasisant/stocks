/**
 * The alert editor's arithmetic, kept out of the component so it can be read
 * on its own.
 *
 * What an alert *is* — which types exist, which number each asks for, what to
 * prefill — is the server's answer (`/alert-types`, from `config.ALERT_FORMS`).
 * What is decided here is only how a rule reads back and when a draft is worth
 * sending.
 */

import { percent } from "../../shell/format";
import { typed, typedPrice } from "../../shell/numbers";
import type { Quick } from "../../ui/NumPad";
import type { Translate } from "./format";
import type { AlertForm, AlertRule } from "./types";

/** Python's `%g`: 5 prints as "5" and 120.50 as "120.5", with the reader's mark. */
export function num(value: number): string {
  return typed(Number(value.toPrecision(6)));
}

/** One rule as a line: "Price above 120.5", "Drawdown ≥ 5% (252d)". */
export function summary(rule: AlertRule, t: Translate): string {
  const parts = [t(`widgets.alert_t_${rule.type}`)];
  if (rule.price !== null && rule.price !== undefined) parts.push(num(rule.price));
  if (rule.pct !== null && rule.pct !== undefined) parts.push(`${num(rule.pct)}%`);
  if (rule.level !== null && rule.level !== undefined) parts.push(num(rule.level));
  if (rule.window) parts.push(`(${rule.window}d)`);
  return parts.join(" ");
}

/** A blank rule of this type, prefilled the way the app prefills it. */
export function draft(form: AlertForm): AlertRule {
  const rule: AlertRule = { type: form.type };
  if (form.field) rule[form.field] = form.default ?? 0;
  if (form.window !== null) rule.window = form.window;
  return rule;
}

/**
 * Whether a draft is worth sending.
 *
 * A threshold of zero is nothing anybody meant: no price is ever below 0, and a
 * 0% move fires on every tick. The levels are exempt — RSI 0 is a real number,
 * so there only a figure off its 0–100 scale is refused — as is a window that is
 * not at least two whole days.
 */
export function complete(form: AlertForm, rule: AlertRule): boolean {
  if (form.field === "price" || form.field === "pct") {
    const value = rule[form.field];
    if (typeof value !== "number" || !(value > 0)) return false;
  }
  if (form.field === "level") {
    const level = rule.level;
    if (typeof level !== "number" || !(level >= 0 && level <= 100)) return false;
  }
  if (form.window === null) return true;
  return Number.isInteger(rule.window) && (rule.window ?? 0) >= 2;
}

/** The rule as the API takes it: the fields this type does not use stay out. */
export function payload(form: AlertForm, rule: AlertRule): AlertRule {
  const out: AlertRule = { type: form.type };
  if (form.field) out[form.field] = rule[form.field];
  if (rule.window !== null && rule.window !== undefined) out.window = rule.window;
  return out;
}

/**
 * Where this rule already stands in the list, or -1.
 *
 * Two rules alike in type, threshold and window fire the same message twice,
 * so the editor refuses the second rather than storing it; the server drops a
 * repeat too (`watchlist.unique_alerts`).
 */
export function duplicateAt(rules: AlertRule[], rule: AlertRule): number {
  const fields = ["price", "pct", "level", "window"] as const;
  return rules.findIndex(
    (one) =>
      one.type === rule.type &&
      fields.every((field) => (one[field] ?? null) === (rule[field] ?? null)),
  );
}

/** Whether an alert of this type, at `level`, is already met by a price of `now`. */
function met(type: string, level: number, now: number): boolean {
  return type === "below" ? now <= level : now >= level;
}

/**
 * What a price threshold means beside the price of now: how far off it is, or
 * that it is there already and would fire at the next check. Null for the
 * types that ask for no price, and while there is none to compare with.
 */
export function reading(
  rule: AlertRule,
  now: number | null | undefined,
  t: Translate,
): string | null {
  if ((rule.type !== "above" && rule.type !== "below") || !now) return null;
  const said = { now: typedPrice(now) };
  const level = rule.price;
  if (!level || !(level > 0)) return t("widgets.alert_now", said);
  if (met(rule.type, level, now)) return t("widgets.alert_met", said);
  return t(`widgets.alert_off_${rule.type}`, {
    ...said,
    pct: percent(Math.abs(level / now - 1), { digits: 1 }),
  });
}

const PCTS = [3, 5, 10, 20];
const LEVELS: Record<string, number[]> = {
  rsi_below: [20, 25, 30, 40],
  rsi_above: [60, 70, 75, 80],
};
const WINDOWS: Record<string, number[]> = {
  rsi_below: [7, 14, 21],
  rsi_above: [7, 14, 21],
  sma_cross: [20, 50, 100, 200],
};

/** The number pad's shortcuts for a type's threshold: steps off the price of
    now on the side the alert waits for, or the round figures of its scale. */
export function quickValues(
  form: AlertForm,
  now: number | null | undefined,
  t: Translate,
): Quick[] {
  if (form.field === "price") {
    if (!now) return [];
    const side = form.type === "below" ? -1 : 1;
    return [
      { label: t("widgets.alert_quick_now"), text: typedPrice(now) },
      ...[0.05, 0.1, 0.2].map((step) => ({
        label: percent(side * step, { digits: 0, signed: "always" }),
        text: typedPrice(now * (1 + side * step)),
      })),
    ];
  }
  if (form.field === "pct")
    return PCTS.map((n) => ({
      label: percent(n / 100, { digits: 0 }),
      text: String(n),
    }));
  return (LEVELS[form.type] ?? []).map((n) => ({ label: String(n), text: String(n) }));
}

/** The same for its window, in trading days: the spans the indicator is read at. */
export function quickWindows(form: AlertForm): Quick[] {
  return (WINDOWS[form.type] ?? [63, 126, 252]).map((n) => ({
    label: String(n),
    text: String(n),
  }));
}
