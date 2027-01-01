/**
 * The question Review hands the assistant, written from the rows on screen.
 *
 * The assistant starts from the page's read rather than re-deriving one: each
 * name with its verdict, weight and target, the money and tax of the move,
 * both scores, the reasons in words and the few figures the scores leaned on.
 * It is built from the filtered rows, so a reader looking at one sector asks
 * about that sector. It is sent at once, in a new conversation
 * (`askAssistant` with `fresh`), and the reader's bubble folds it to its first
 * lines.
 *
 * The chat refuses a message over 4,000 characters (`routes/chat/turns.py`
 * `MAX_MESSAGE`), so rows are added in the page's own order — actions first —
 * until the budget is spent, and the rest are counted, not dropped silently.
 */

import { maybe, sectorKey } from "../sentiment/format";
import { countryName } from "./countries";
import { planMoves, waitingMoves } from "./filter";
import { OWN_LABEL, foreign, longDay, metric, score } from "./format";
import type { Review, ReviewNote, ReviewRow } from "./types";
import { price as money, percent } from "../../shell/format";

type T = (key: string, slots?: Record<string, string | number>) => string;

/** Under `MAX_MESSAGE` with room for a line the reader adds. */
export const BUDGET = 3800;

/** The figures a line carries, the first three a row has. */
const FIGURES = ["pe_fwd", "owner_fcf_yield", "fcf_yield", "roic", "revenue_growth"];

function line(row: ReviewRow, data: Review, t: T, lang: string): string {
  const name = row.symbol || row.ticker;
  const sector = row.sector
    ? (maybe(t, `sentiment.sector_${sectorKey(row.sector)}`) ?? row.sector)
    : null;
  const tags = [sector, foreign(row, data.base)].filter(Boolean);
  const head = tags.length ? `${name} (${tags.join(", ")})` : name;
  const parts: string[] = [t(`review.verdict_${row.verdict}`)];
  if (row.held) {
    const weight = percent(row.weight, { lang });
    const target = percent(row.target_weight, { lang });
    if (weight)
      parts[0] +=
        target && target !== weight ? `, ${weight} → ${target}` : `, ${weight}`;
    const move = money(row.delta, { currency: data.base, lang, signed: true });
    const tax = money(row.tax, { currency: data.plan.tax_currency, lang });
    if (move)
      parts[0] += tax ? ` (${move}, ${t("review.col_tax")} ${tax})` : ` (${move})`;
    const pnl = percent(row.pnl_pct, { lang });
    if (pnl) parts.push(`${t("review.col_pnl")} ${pnl}`);
  } else {
    const target = percent(row.target_weight, { lang });
    const move = money(row.delta, { currency: data.base, lang, signed: true });
    if (target && move) parts[0] += `, → ${target} (${move})`;
  }
  if (row.quality !== null && row.cheapness !== null) {
    parts.push(
      t("review.prompt_scores", {
        quality: score(row.quality) ?? "",
        cheapness: score(row.cheapness) ?? "",
      }),
    );
  }
  const reasons = row.reasons.slice(0, 3).map((code) => t(`review.reason_${code}`));
  if (reasons.length) parts.push(reasons.join("; "));
  const figures: string[] = [];
  for (const key of FIGURES) {
    if (figures.length === 3) break;
    // Owner FCF already says what plain FCF would; one of the two.
    if (key === "fcf_yield" && row.metrics.owner_fcf_yield != null) continue;
    const value = metric(key, row.metrics[key], lang);
    if (!value) continue;
    const label = t(OWN_LABEL.has(key) ? `review.metric_${key}` : `kpi.${key}.label`);
    figures.push(`${label} ${value}`);
  }
  if (figures.length) parts.push(figures.join(", "));
  if (!row.held && row.buy_after)
    parts.push(
      t("review.buy_after", { ticker: row.symbol, date: longDay(row.buy_after, lang) }),
    );
  return `- ${head}: ${parts.join(" · ")}`;
}

/** A book-level note in words, the same on the page and in the prompt. */
export function noteText(
  note: ReviewNote,
  taxCurrency: string,
  t: T,
  lang: string,
): string {
  const na = t("review.na");
  const text = t(`review.note_${note.key}`, {
    count: note.count ?? 0,
    sector: note.sector
      ? (maybe(t, `sentiment.sector_${sectorKey(note.sector)}`) ?? note.sector)
      : "",
    country: note.country ? countryName(note.country, lang) : "",
    currency: note.currency ?? "",
    weight: percent(note.weight, { lang }) ?? na,
    amount: money(note.amount, { currency: taxCurrency, lang }) ?? na,
    tickers: (note.tickers ?? []).join(", "),
    bucket: note.bucket ? t(`profile.plan_bucket_${note.bucket}`) : "",
    target: percent(note.target ?? null, { lang }) ?? na,
  });
  const parts = [text];
  if (note.day) {
    parts.push(t(`review.note_${note.key}_window`, { date: note.day }));
  }
  if (note.crypto_day) {
    parts.push(t(`review.note_${note.key}_crypto`, { date: note.crypto_day }));
  }
  return parts.join(" ");
}

/**
 * The prompt. `filter` is the filter already in words ("Technology · 5–10%"),
 * empty when nothing is filtered.
 */
export function buildPrompt(data: Review, t: T, lang: string, filter = ""): string {
  const head = [
    t("review.prompt_intro", { date: longDay(data.as_of, lang), base: data.base }),
  ];
  if (filter) head.push(t("review.prompt_filter", { filter }));
  if (data.held.length) {
    const { out, into } = planMoves(data);
    head.push(
      out.length + into.length === 0
        ? t("review.prompt_stay")
        : t("review.prompt_plan", {
            sells: money(data.plan.sells, { currency: data.base, lang }) ?? "—",
            buys: money(data.plan.buys, { currency: data.base, lang }) ?? "—",
            tax:
              money(data.plan.tax, { currency: data.plan.tax_currency, lang }) ??
              t("review.na"),
          }),
    );
    const waiting = waitingMoves(data);
    if (waiting.length)
      head.push(
        t("review.prompt_wait", {
          tickers: waiting.map((row) => row.symbol || row.ticker).join(", "),
        }),
      );
    // The book-level notes are the whole book's, filtered or not.
    for (const note of data.notes ?? [])
      head.push(noteText(note, data.plan.tax_currency, t, lang));
  }
  const tail = t("review.prompt_ask");

  const sections: { title: string; rows: ReviewRow[] }[] = [
    { title: t("review.prompt_held"), rows: data.held },
    { title: t("review.prompt_outside"), rows: data.candidates },
  ].filter((section) => section.rows.length > 0);

  const lines: string[] = [];
  // Room for the "and N more" line, whatever N turns out to be.
  const reserve = t("review.prompt_more", { count: 999 }).length + 2;
  let used = head.join("\n").length + tail.length + 4 + reserve;
  let left = 0;
  for (const section of sections) {
    let titled = false;
    for (const row of section.rows) {
      const text = line(row, data, t, lang);
      const cost = text.length + 1 + (titled ? 0 : section.title.length + 2);
      if (left > 0 || used + cost > BUDGET) {
        left += 1;
        continue;
      }
      if (!titled) {
        lines.push("", section.title);
        titled = true;
      }
      lines.push(text);
      used += cost;
    }
  }
  if (left > 0) lines.push(t("review.prompt_more", { count: left }));
  return [...head, ...lines, "", tail].join("\n");
}
