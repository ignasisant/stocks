/**
 * "What moved my portfolio": the Real performance window, taken apart.
 *
 * The TWR and the IRR say how much; this says why, in the reporting currency
 * and in bars that add up exactly to the closing value. It reads the window
 * the tab's selector already holds and the same value path the card above it
 * does — so the two cannot describe different days.
 */

import { useState } from "react";
import { get } from "../../shell/api";
import { SidePanel } from "../../ui/SidePanel";
import { Loaded, Skeleton } from "../../shell/Layout";
import { useLang, useT } from "../../shell/i18n";
import { useCurrency } from "../../shell/session";
import { TickerCell } from "../../shell/tickers";
import { useApi } from "../../shell/useApi";
import type { Attribution, AttributionMover, RiskPeriod } from "./api";
import { Waterfall, type WaterfallBar } from "./charts";
import { Caption, Card, MissingPrices } from "./ui";
import { compactMoneyIn, moneyIn, percent } from "../../shell/format";

/** The bars in the order they add up; a step that is zero is not drawn. */
export function waterfallBars(
  data: Attribution,
  label: (key: string) => string,
  help: (key: string) => string,
): WaterfallBar[] {
  const steps: [string, number][] = [
    ["contributions", data.contributions],
    ["price", data.price],
    ["fx", data.fx],
    ["dividends", data.dividends],
    ["fees", data.fees],
    ["other", data.other],
    ["paid_out", data.paid_out],
  ];
  return [
    {
      key: "start",
      label: label("start"),
      kind: "total",
      amount: data.start_value ?? 0,
    },
    ...steps
      .filter(
        ([key, amount]) => amount !== 0 || key === "contributions" || key === "price",
      )
      .map(([key, amount]): WaterfallBar => ({
        key,
        label: label(key),
        kind: "step",
        amount,
        help: help(key),
      })),
    { key: "end", label: label("end"), kind: "total", amount: data.end_value ?? 0 },
  ];
}

function MoverList({
  rows,
  money,
  share,
}: {
  rows: AttributionMover[];
  money: (value: number) => string;
  share: (value: number | null) => string | null;
}) {
  return (
    <ul>
      {rows.map((row) => (
        <li key={row.ticker} className="ag-row-reach">
          <TickerCell ticker={row.ticker} name={false} className="pf-ticker" />
          <span className="pf-attr-figures">
            {share(row.share) ? (
              <small className="pf-attr-share">{share(row.share)}</small>
            ) : null}
            <strong className={row.amount >= 0 ? "pf-up" : "pf-down"}>
              {money(row.amount)}
            </strong>
          </span>
        </li>
      ))}
    </ul>
  );
}

function Movers({
  title,
  rows,
  money,
  share,
}: {
  title: string;
  rows: AttributionMover[];
  money: (value: number) => string;
  share: (value: number | null) => string | null;
}) {
  if (!rows.length) return null;
  return (
    <div className="pf-attr-list">
      <h3>{title}</h3>
      <MoverList rows={rows} money={money} share={share} />
    </div>
  );
}

export default function AttributionCard({ period }: { period: RiskPeriod }) {
  const t = useT();
  const lang = useLang();
  const base = useCurrency();
  const money = moneyIn(lang, base);
  const axisMoney = compactMoneyIn(lang, base);
  const [all, setAll] = useState(false);
  const share = (value: number | null) =>
    value === null ? null : percent(value, { lang, digits: 0 });
  const attribution = useApi(
    () => get<Attribution>("/portfolio/attribution", { base, window: period }),
    [base, period],
  );
  return (
    <Card title={t("portfolio.attr_title")} sub={t("portfolio.attr_sub")}>
      <Loaded query={attribution} skeleton={<Skeleton rows={4} />}>
        {(data) => {
          if (data.end_value === null)
            return <Caption>{t("portfolio.attr_empty")}</Caption>;
          const bars = waterfallBars(
            data,
            (key) => t(`portfolio.attr_${key}`),
            (key) => t(`portfolio.attr_${key}_help`),
          );
          const fmt = (value: number, signed = false) => money(value, { signed }) ?? "";
          return (
            <>
              <Waterfall
                rows
                bars={bars}
                money={fmt}
                axisMoney={(value) => axisMoney(value) ?? ""}
                summary={`${t("portfolio.attr_title")}: ${bars
                  .map((bar) => `${bar.label} ${fmt(bar.amount, bar.kind === "step")}`)
                  .join(", ")}`}
              />
              <div className="pf-attr-movers">
                <Movers
                  title={t("portfolio.attr_contributors")}
                  rows={data.contributors}
                  money={(v) => fmt(v, true)}
                  share={share}
                />
                <Movers
                  title={t("portfolio.attr_detractors")}
                  rows={data.detractors}
                  money={(v) => fmt(v, true)}
                  share={share}
                />
              </div>
              {data.movers.length >
              data.contributors.length + data.detractors.length ? (
                <button
                  type="button"
                  className="ag-btn pf-attr-all-btn"
                  onClick={() => setAll(true)}
                >
                  {t("portfolio.attr_all")}
                </button>
              ) : null}
              {all ? (
                <SidePanel
                  label={t("portfolio.attr_all_title")}
                  onClose={() => setAll(false)}
                >
                  <div className="pf-attr-list pf-attr-all">
                    <p className="pf-caption">{t("portfolio.attr_share_help")}</p>
                    <MoverList
                      rows={data.movers}
                      money={(v) => fmt(v, true)}
                      share={share}
                    />
                  </div>
                </SidePanel>
              ) : null}
              <Caption>{t("portfolio.attr_note")}</Caption>
              <MissingPrices tickers={data.missing} />
            </>
          );
        }}
      </Loaded>
    </Card>
  );
}
