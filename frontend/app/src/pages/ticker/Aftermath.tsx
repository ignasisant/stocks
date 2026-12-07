/**
 * What happened to the price after insiders' earlier open-market trades.
 * Hindsight, not a signal: the card says so and never scores a person.
 */

import { useLang, useT } from "../../shell/i18n";
import { calendarDay } from "../../shell/dates";
import { DASH, decimal, isNum, compactMoneyIn } from "../../shell/format";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card, Scroll } from "./ui";
import type { InsiderAftermath, InsiderAfterRow } from "./types";

const pct = (value: number | null | undefined) =>
  isNum(value) ? `${decimal(value, { digits: 1, signed: "always" })}%` : DASH;

/** Share of calls that went the way the insider traded, as a count of the total. */
export function tally(right: number, total: number): string {
  return total > 0 ? `${right}/${total}` : DASH;
}

/** A row's tone: green when the move favoured the trade, red when it did not. */
export function toneOf(row: InsiderAfterRow): "tk-is-up" | "tk-is-down" | "tk-is-gray" {
  if (row.right === null || row.right === undefined) return "tk-is-gray";
  return row.right ? "tk-is-up" : "tk-is-down";
}

export function AftermathSection({ data }: { data: InsiderAftermath }) {
  const t = useT();
  const lang = useLang();
  if (!data.rows.length) return null;
  const money = (v: number | null, side: "buy" | "sell") =>
    v === null
      ? DASH
      : `${side === "buy" ? "+" : "−"}${
          (data.currency
            ? compactMoneyIn(lang, data.currency)(Math.abs(v))
            : decimal(Math.abs(v), { digits: 0 })) ?? DASH
        }`;
  return (
    <Card
      fold="aftermath"
      title={t("ticker.aftermath_title")}
      note={t("ticker.aftermath_caption")}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.aftermath_buys")}
          value={tally(data.buys_right, data.buys)}
          note={t("ticker.aftermath_buys_note")}
        />
        <Kpi
          label={t("ticker.aftermath_sells")}
          value={tally(data.sells_right, data.sells)}
          note={t("ticker.aftermath_sells_note")}
        />
      </KpiGrid>
      <Scroll>
        <table className="tk-table">
          <thead>
            <tr>
              <th>{t("ticker.aftermath_col_date")}</th>
              <th>{t("ticker.aftermath_col_insider")}</th>
              <th>{t("ticker.aftermath_col_value")}</th>
              <th>{t("ticker.aftermath_col_since")}</th>
              <th>{t("ticker.aftermath_col_early")}</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={`${r.date}:${r.insider}:${r.side}`}>
                <td>{calendarDay(r.date, undefined, false)}</td>
                <td className="tk-holder-name tk-aftermath-who">
                  {r.insider}
                  {r.role ? (
                    <span className="tk-is-gray tk-aftermath-role">{r.role}</span>
                  ) : null}
                </td>
                <td>{money(r.value, r.side)}</td>
                <td className={toneOf(r)}>{pct(r.move_pct)}</td>
                <td>{pct(r.early_pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Scroll>
      <p className="tk-note">{t("ticker.aftermath_foot")}</p>
    </Card>
  );
}
