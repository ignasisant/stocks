/**
 * Three reads of the annual statements, one card each: how the margins moved,
 * what pay in shares costs against the cash a business makes, and Piotroski's
 * nine signs of financial health.
 *
 * A figure the statements do not carry is a dash, never a zero: a bank has no
 * gross profit, and a company that pays nothing in shares has no such line.
 */

import { useLang, useT } from "../../shell/i18n";
import { DASH, compactMoneyIn, decimal, isNum } from "../../shell/format";
import { Kpi, KpiGrid, type Tone } from "../../ui/Kpi";
import { Card, Note, Scroll } from "./ui";
import type { FinancialHealth, Margins, StockPay } from "./types";

const pct = (value: number | null | undefined, signed = false) =>
  isNum(value)
    ? `${decimal(value, { digits: 1, signed: signed ? "always" : undefined })}%`
    : DASH;

// ------------------------------------------------------------------ margins

const MARGIN_KEYS = ["gross", "operating", "net", "fcf"] as const;

/** Points the latest margin sits above (+) or below (-) the first year's. */
export function drift(
  rows: Margins["rows"],
  key: (typeof MARGIN_KEYS)[number],
): number | null {
  const seen = rows.filter((r) => isNum(r[key]));
  if (seen.length < 2) return null;
  return (seen[seen.length - 1]![key] as number) - (seen[0]![key] as number);
}

export function MarginsSection({ data }: { data: Margins }) {
  const t = useT();
  if (!data.rows.length) return null;
  const last = data.rows[data.rows.length - 1]!;
  const first = data.rows[0]!;
  return (
    <Card
      fold="margins"
      title={t("ticker.margins_title")}
      note={t("ticker.margins_caption", { from: first.year, to: last.year })}
    >
      <KpiGrid>
        {MARGIN_KEYS.filter((k) => isNum(last[k])).map((key) => {
          const move = drift(data.rows, key);
          const tone: Tone | null =
            move === null
              ? null
              : Math.abs(move) < 0.5
                ? "flat"
                : move > 0
                  ? "up"
                  : "down";
          return (
            <Kpi
              key={key}
              label={t(`ticker.margins_${key}`)}
              value={pct(last[key])}
              note={
                move === null
                  ? undefined
                  : t("ticker.margins_vs_first", {
                      points: decimal(move, { digits: 1, signed: "always" }),
                      year: first.year,
                    })
              }
              noteTone={tone}
              help={t(`ticker.margins_${key}_help`)}
            />
          );
        })}
      </KpiGrid>
      <Scroll>
        <table className="tk-table">
          <thead>
            <tr>
              <th>{t("ticker.col_year")}</th>
              {MARGIN_KEYS.map((k) => (
                <th key={k}>{t(`ticker.margins_${k}_short`)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...data.rows].reverse().map((r) => (
              <tr key={r.year}>
                <td>{r.year}</td>
                {MARGIN_KEYS.map((k) => (
                  <td key={k}>{pct(r[k])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </Scroll>
    </Card>
  );
}

// ---------------------------------------------------------------- stock pay

export function StockPaySection({ data }: { data: StockPay }) {
  const t = useT();
  const lang = useLang();
  if (!data.rows.length) return null;
  const money = data.currency ? compactMoneyIn(lang, data.currency) : null;
  const cash = (value: number | null) => (money ? (money(value) ?? DASH) : DASH);
  const latest = data.rows[data.rows.length - 1]!;
  const dilution = latest.shares_change_pct;
  return (
    <Card
      fold="stockpay"
      title={t("ticker.stockpay_title")}
      note={t("ticker.stockpay_caption")}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.stockpay_real")}
          value={cash(latest.real_fcf)}
          note={t("ticker.stockpay_real_note", { cash: cash(latest.fcf) })}
          help={t("ticker.stockpay_real_help")}
        />
        <Kpi
          label={t("ticker.stockpay_pct_fcf")}
          value={pct(latest.sbc_pct_fcf)}
          valueTone={
            isNum(latest.sbc_pct_fcf) && latest.sbc_pct_fcf >= 25 ? "warn" : null
          }
          help={t("ticker.stockpay_pct_fcf_help")}
        />
        <Kpi
          label={t("ticker.stockpay_pct_revenue")}
          value={pct(latest.sbc_pct_revenue)}
        />
        <Kpi
          label={t("ticker.stockpay_shares")}
          value={pct(dilution, true)}
          valueTone={
            !isNum(dilution)
              ? null
              : dilution > 1
                ? "warn"
                : dilution < -1
                  ? "up"
                  : null
          }
          help={t("ticker.stockpay_shares_help")}
        />
      </KpiGrid>
      <Scroll>
        <table className="tk-table">
          <thead>
            <tr>
              <th>{t("ticker.col_year")}</th>
              <th>{t("ticker.stockpay_col_pay")}</th>
              <th>{t("ticker.stockpay_col_fcf")}</th>
              <th>{t("ticker.stockpay_col_real")}</th>
            </tr>
          </thead>
          <tbody>
            {[...data.rows].reverse().map((r) => (
              <tr key={r.year}>
                <td>{r.year}</td>
                <td>{cash(r.sbc)}</td>
                <td>{cash(r.fcf)}</td>
                <td>{cash(r.real_fcf)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Scroll>
    </Card>
  );
}

// ------------------------------------------------------------------- health

const GROUPS = ["profit", "balance", "efficiency"] as const;

/** Piotroski's bands: 7-9 strong, 0-3 weak. */
export function healthBand(score: number): "strong" | "mixed" | "weak" {
  return score >= 7 ? "strong" : score <= 3 ? "weak" : "mixed";
}

export function HealthSection({ data }: { data: FinancialHealth }) {
  const t = useT();
  if (!data.signals.length || data.score === null) return null;
  const band = healthBand(data.score);
  const tone: Tone = band === "strong" ? "up" : band === "weak" ? "down" : "warn";
  return (
    <Card
      fold="health"
      title={t("ticker.health_title")}
      note={t("ticker.health_caption", { year: data.year ?? "" })}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.health_score")}
          value={`${data.score}/${data.judged}`}
          valueTone={tone}
          note={t(`ticker.health_band_${band}`)}
          noteTone={tone}
          help={t("ticker.health_score_help")}
        />
      </KpiGrid>
      {GROUPS.map((group) => (
        <div key={group} className="tk-health-group">
          <h3 className="tk-health-head">{t(`ticker.health_group_${group}`)}</h3>
          <ul className="tk-health-list">
            {data.signals
              .filter((s) => s.group === group)
              .map((s) => (
                <li key={s.key} className="tk-health-row">
                  <span
                    className={
                      s.passed === null
                        ? "tk-is-gray"
                        : s.passed
                          ? "tk-is-up"
                          : "tk-is-down"
                    }
                    aria-label={t(
                      s.passed === null
                        ? "ticker.health_unknown"
                        : s.passed
                          ? "ticker.health_yes"
                          : "ticker.health_no",
                    )}
                  >
                    {s.passed === null ? "–" : s.passed ? "✓" : "✕"}
                  </span>
                  <span>{t(`ticker.health_${s.key}`)}</span>
                </li>
              ))}
          </ul>
        </div>
      ))}
      <Note>{t("ticker.health_foot")}</Note>
    </Card>
  );
}
