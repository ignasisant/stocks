/**
 * Bear, base and bull values from the DCF's own model, and the growth the
 * market price asks of the next five years. Same arithmetic as the DCF card
 * with other inputs; an illustration of assumptions, never a target.
 */

import { useLang, useT } from "../../shell/i18n";
import { DASH, decimal, isNum, moneyIn } from "../../shell/format";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card, Scroll, Tag } from "./ui";
import { impliedGrowth, inputsOf, scenarios } from "./scenariomath";
import type { Dcf } from "./types";

const pct = (v: number | null | undefined, signed = false) =>
  isNum(v)
    ? `${decimal(v * 100, { digits: 1, signed: signed ? "always" : undefined })}%`
    : DASH;

export function ScenariosSection({ dcf }: { dcf: Dcf | null }) {
  const t = useT();
  const lang = useLang();
  const inputs = inputsOf(dcf);
  if (!inputs || !dcf) return null;
  const cash = (v: number | null) =>
    isNum(v)
      ? dcf.currency
        ? (moneyIn(lang, dcf.currency)(v, { digits: 2 }) ?? DASH)
        : (decimal(v, { digits: 2 }) ?? DASH)
      : DASH;
  const cases = scenarios(inputs);
  const implied = impliedGrowth(inputs);
  const gap = implied === null ? null : implied - inputs.growth;
  return (
    <Card
      fold="scenarios"
      title={t("ticker.scenarios_title")}
      note={t("ticker.scenarios_caption")}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.scenarios_implied")}
          value={pct(implied)}
          note={t("ticker.scenarios_implied_note")}
        />
        <Kpi
          label={t("ticker.scenarios_history")}
          value={pct(inputs.growth)}
          note={t(`ticker.scenarios_src_${dcf.growth_source ?? "fallback"}`)}
        />
        <Kpi
          label={t("ticker.scenarios_gap")}
          value={
            isNum(gap)
              ? `${decimal(gap * 100, { digits: 1, signed: "always" })} pp`
              : DASH
          }
          note={t("ticker.scenarios_gap_note")}
        />
      </KpiGrid>
      <Scroll>
        <table className="tk-table">
          <thead>
            <tr>
              <th scope="col">{t("ticker.scenarios_case")}</th>
              <th scope="col">{t("ticker.dcf_growth")}</th>
              <th scope="col">{t("ticker.dcf_wacc")}</th>
              <th scope="col">{t("ticker.dcf_value")}</th>
              <th scope="col">{t("ticker.scenarios_vs")}</th>
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <tr key={c.kind}>
                <th scope="row">
                  <Tag
                    tone={
                      c.kind === "bear" ? "red" : c.kind === "bull" ? "green" : "gray"
                    }
                  >
                    {t(`ticker.scenarios_${c.kind}`)}
                  </Tag>
                </th>
                <td>{pct(c.growth)}</td>
                <td>{pct(c.wacc)}</td>
                <td>{cash(c.value)}</td>
                <td
                  className={
                    isNum(c.upside) && c.upside < 0 ? "tk-is-down" : "tk-is-up"
                  }
                >
                  {pct(c.upside, true)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Scroll>
      <p className="tk-note">
        {t("ticker.scenarios_note", { price: cash(inputs.price) })}
      </p>
    </Card>
  );
}
