import { useState } from "react";
import { get } from "../../shell/api";
import { useLang, useT } from "../../shell/i18n";
import { maybe } from "../sentiment/format";
import { Loaded, Skeleton } from "../../shell/Layout";
import { moneyIn, percent } from "../../shell/format";
import { useCurrency } from "../../shell/session";
import { useApi } from "../../shell/useApi";
import type { IndexResult, IndexWindow, Indices } from "./api";
import { Caption, Card, MissingPrices, Segmented } from "./ui";

/**
 * The book and each index on the same money: what the deposits and sales
 * would have made there, as euros, as an IRR and as a TWR.
 *
 * The window opens on the book's first day and stays the default; the shorter
 * ones sit beside it. A figure that could not be read is a dash, never a zero.
 */

/** The book first, then the indices by what the same money made. */
export function tableRows(window: IndexWindow): IndexResult[] {
  const best = (row: IndexResult) => row.gain ?? Number.NEGATIVE_INFINITY;
  const indices = [...window.indices].sort((a, b) => best(b) - best(a));
  return window.book ? [window.book, ...indices] : indices;
}

export default function IndicesCard() {
  const t = useT();
  const lang = useLang();
  const base = useCurrency();
  const money = moneyIn(lang, base);
  const [chosen, setChosen] = useState<IndexWindow["window"]>("inception");
  const query = useApi(() => get<Indices>("/portfolio/indices", { base }), [base]);
  const name = (bench: string) =>
    bench === "book"
      ? t("portfolio.idx_you")
      : (maybe(t, `portfolio.bench_${bench.toLowerCase()}`) ?? bench);
  const pct = (value: number | null) =>
    value === null ? "—" : (percent(value, { lang, signed: true }) ?? "—");
  const cash = (value: number | null) =>
    value === null ? "—" : (money(value, { signed: true }) ?? "—");
  return (
    <Loaded query={query} skeleton={<Skeleton rows={3} />}>
      {(data) => {
        const window = data.windows.find((w) => w.window === chosen) ?? data.windows[0];
        return (
          <Card title={t("portfolio.idx_title")} sub={t("portfolio.idx_sub")}>
            {!window ? (
              <Caption>{t("portfolio.idx_empty")}</Caption>
            ) : (
              <>
                <Segmented
                  label={t("portfolio.return_window")}
                  options={data.windows.map((w) => w.window)}
                  value={window.window}
                  onChange={setChosen}
                  format={(option) =>
                    option === "inception"
                      ? t("portfolio.from_start")
                      : t(`portfolio.period_${option}`)
                  }
                />
                <table className="pf-idx">
                  <thead>
                    <tr>
                      <th>{t("portfolio.idx_index")}</th>
                      <th>{t("portfolio.idx_gain")}</th>
                      <th>{t("portfolio.idx_irr")}</th>
                      <th>{t("portfolio.idx_twr")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tableRows(window).map((row) => (
                      <tr
                        key={row.bench}
                        className={row.bench === "book" ? "pf-idx-you" : ""}
                      >
                        <th scope="row">{name(row.bench)}</th>
                        <td>{cash(row.gain)}</td>
                        <td>{pct(row.irr)}</td>
                        <td>{pct(row.twr)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <Caption>
                  {t(
                    window.annual
                      ? "portfolio.idx_per_year"
                      : "portfolio.idx_over_period",
                  )}
                </Caption>
              </>
            )}
            <MissingPrices tickers={data.missing} />
          </Card>
        );
      }}
    </Loaded>
  );
}
