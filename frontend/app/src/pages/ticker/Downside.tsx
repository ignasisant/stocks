/**
 * What a fall would cost the reader's own position: the money at risk on a bad
 * day and a ladder of prices, their own exit rules among them. A cost of a
 * hypothetical, never a forecast.
 */

import { useLang, useT } from "../../shell/i18n";
import { DASH, decimal, isNum, moneyIn } from "../../shell/format";
import { MASK, amountsHidden } from "../../shell/privacy";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card, Scroll } from "./ui";
import type { Downside, DownsideStep } from "./types";

const pct = (value: number | null | undefined) =>
  isNum(value) ? `${decimal(value, { digits: 1, signed: "always" })}%` : DASH;

/** The row's name key and its params: a round fall, the year's low or a rule. */
export function stepLabel(s: DownsideStep): {
  key: string;
  params: Record<string, string>;
} {
  if (s.kind === "low") return { key: "ticker.downside_low", params: {} };
  if (s.kind === "rule") {
    const level = isNum(s.level) ? decimal(s.level, { digits: 0 }) : DASH;
    return { key: `ticker.downside_rule_${s.rule}`, params: { level } };
  }
  return {
    key: "ticker.downside_fall",
    params: { drop: decimal(Math.abs(s.drop_pct), { digits: 0 }) },
  };
}

export function DownsideSection({ data }: { data: Downside }) {
  const t = useT();
  const lang = useLang();
  if (!data.held || !isNum(data.value) || !data.base) return null;
  const base = moneyIn(lang, data.base);
  const money = (v: number | null | undefined) =>
    isNum(v) ? (base(v, { digits: 0 }) ?? DASH) : DASH;
  const quote = (v: number) =>
    (data.currency
      ? moneyIn(lang, data.currency)(v, { digits: 2 })
      : decimal(v, { digits: 2 })) ?? DASH;
  return (
    <Card
      fold="downside"
      title={t("ticker.downside_title")}
      note={t("ticker.downside_caption")}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.downside_position")}
          value={money(data.value)}
          note={
            isNum(data.shares)
              ? t("ticker.downside_shares", {
                  count: amountsHidden()
                    ? MASK
                    : (decimal(data.shares, { digits: 2 }) ?? DASH),
                })
              : DASH
          }
        />
        <Kpi
          label={t("ticker.downside_var")}
          value={money(data.var_loss)}
          valueTone={isNum(data.var_loss) ? "down" : null}
          note={
            isNum(data.var_pct)
              ? t("ticker.downside_var_note", { pct: pct(data.var_pct) })
              : t("ticker.downside_no_var")
          }
          help={t("ticker.downside_var_help")}
        />
        <Kpi
          label={t("ticker.downside_cvar")}
          value={money(data.cvar_loss)}
          valueTone={isNum(data.cvar_loss) ? "down" : null}
          note={
            isNum(data.cvar_pct)
              ? t("ticker.downside_cvar_note", { pct: pct(data.cvar_pct) })
              : DASH
          }
          help={t("ticker.downside_cvar_help")}
        />
        <Kpi
          label={t("ticker.downside_high")}
          value={money(data.from_high_loss)}
          valueTone={
            isNum(data.from_high_loss) && data.from_high_loss < 0 ? "down" : null
          }
          note={pct(data.from_high_pct)}
        />
      </KpiGrid>
      {data.steps.length ? (
        <Scroll>
          <table className="tk-table">
            <thead>
              <tr>
                <th>{t("ticker.downside_col_when")}</th>
                <th>{t("ticker.downside_col_price")}</th>
                <th>{t("ticker.downside_col_drop")}</th>
                <th>{t("ticker.downside_col_loss")}</th>
              </tr>
            </thead>
            <tbody>
              {data.steps.map((s) => {
                const label = stepLabel(s);
                return (
                  <tr key={`${s.kind}:${s.rule ?? ""}:${s.price}`}>
                    <td className="tk-holder-name">
                      {t(label.key, label.params)}
                      {s.kind === "rule" ? (
                        <span className="tk-is-gray tk-aftermath-role">
                          {t("ticker.downside_yours")}
                        </span>
                      ) : null}
                    </td>
                    <td>{quote(s.price)}</td>
                    <td className="tk-is-down">{pct(s.drop_pct)}</td>
                    <td className="tk-is-down">{money(s.loss)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Scroll>
      ) : null}
      <p className="tk-note">{t("ticker.downside_foot")}</p>
    </Card>
  );
}
