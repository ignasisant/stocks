/**
 * What a company paid per share, year by year: the yield now, the payout, the
 * run of raises and the growth rate. Everything is a payment that went ex, not
 * an announcement or a projection.
 */

import { useLang, useT } from "../../shell/i18n";
import { DASH, decimal, isNum, moneyIn } from "../../shell/format";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card, Scroll } from "./ui";
import type { DividendRecord } from "./types";

const pct = (value: number | null | undefined, signed = false) =>
  isNum(value)
    ? `${decimal(value, { digits: 1, signed: signed ? "always" : undefined })}%`
    : DASH;

/** A cut or a flat year breaks the run; over 100 % of earnings is not sustainable. */
export function payoutTone(payout: number | null | undefined) {
  return isNum(payout) && payout > 100 ? ("warn" as const) : null;
}

export function DividendSection({ data }: { data: DividendRecord }) {
  const t = useT();
  const lang = useLang();
  if (!data.rows.length) return null;
  const cash = data.currency
    ? (value: number | null | undefined) =>
        isNum(value) ? moneyIn(lang, data.currency!)(value, { digits: 2 }) : DASH
    : (value: number | null | undefined) => decimal(value, { digits: 2 }) ?? DASH;
  return (
    <Card
      fold="dividend"
      title={t("ticker.dividend_title")}
      note={t("ticker.dividend_caption")}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.dividend_yield")}
          value={pct(data.yield_pct)}
          note={t("ticker.dividend_ttm", { cash: cash(data.ttm) ?? DASH })}
          help={t("ticker.dividend_yield_help")}
        />
        <Kpi
          label={t("ticker.dividend_payout")}
          value={pct(data.payout_pct)}
          valueTone={payoutTone(data.payout_pct)}
          help={t("ticker.dividend_payout_help")}
        />
        <Kpi
          label={t("ticker.dividend_streak")}
          value={t("ticker.dividend_streak_years", { count: data.streak })}
          help={t("ticker.dividend_streak_help")}
        />
        <Kpi
          label={t("ticker.dividend_cagr")}
          value={pct(data.cagr_pct, true)}
          valueTone={isNum(data.cagr_pct) ? (data.cagr_pct > 0 ? "up" : "down") : null}
          help={t("ticker.dividend_cagr_help")}
        />
      </KpiGrid>
      <Scroll>
        <table className="tk-table">
          <thead>
            <tr>
              <th>{t("ticker.col_year")}</th>
              <th>{t("ticker.dividend_col_paid")}</th>
              <th>{t("ticker.dividend_col_count")}</th>
              <th>{t("ticker.dividend_col_change")}</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={r.year}>
                <td>{r.year}</td>
                <td>{cash(r.paid)}</td>
                <td>{r.count}</td>
                <td
                  className={
                    !isNum(r.change_pct)
                      ? undefined
                      : r.change_pct > 0.5
                        ? "tk-is-up"
                        : r.change_pct < -0.5
                          ? "tk-is-down"
                          : "tk-is-gray"
                  }
                >
                  {pct(r.change_pct, true)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Scroll>
    </Card>
  );
}
