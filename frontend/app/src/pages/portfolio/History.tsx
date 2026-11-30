/**
 * The book's own history: what was put in against what it is worth.
 *
 * Sits under the positions table, and asks the server for the window rather
 * than slicing a long series locally. That is not laziness — the y-axis has to
 * rescale to what is on screen, and the TWR index the same endpoint carries is
 * rebased to the requested window, so a client that fetched everything and
 * sliced it would draw a one-month chart starting at last year's cumulative
 * return.
 */

import { among, useKept } from "../../shell/viewMemory";

import { get } from "../../shell/api";
import { useApi } from "../../shell/useApi";
import { Loaded, Skeleton } from "../../shell/Layout";
import { useLang, useT } from "../../shell/i18n";
import { useCurrency } from "../../shell/session";
import type { History as HistoryData } from "./api";
import { BookHistory } from "./charts";
import { Caption, Card, MissingPrices, Segmented } from "./ui";
import { compactMoneyIn, moneyIn, percent } from "../../shell/format";

// The codes the API accepts. Only "all" is translated: the rest are read as
// durations in every language this ships in.
const WINDOWS = ["1m", "3m", "6m", "1y", "ytd", "all"] as const;
type Window = (typeof WINDOWS)[number];

export default function History() {
  const t = useT();
  const lang = useLang();
  const base = useCurrency();
  const money = moneyIn(lang, base);
  const axisMoney = compactMoneyIn(lang, base);
  const [window, setWindow] = useKept<Window>(
    "portfolio.history.window",
    "all",
    among(WINDOWS),
  );

  const query = useApi(
    () => get<HistoryData>("/portfolio/history", { base, window }),
    [base, window],
  );

  // Months name a long window's ticks; inside one the three ticks would read
  // "oct 26, oct 26, nov 26", so a window shorter than a year names the day.
  const date = new Intl.DateTimeFormat(
    lang,
    window === "1y" || window === "all"
      ? { month: "short", year: "2-digit" }
      : { day: "numeric", month: "short" },
  );
  const formatDate = (iso: string) => date.format(new Date(`${iso}T00:00:00`));
  const day = new Intl.DateTimeFormat(lang, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
  const formatDay = (iso: string) => day.format(new Date(`${iso}T00:00:00`));

  return (
    <Card title={t("portfolio.injected_vs_value")}>
      <Segmented
        label={t("portfolio.range")}
        options={WINDOWS}
        value={window}
        onChange={setWindow}
        format={(option) =>
          option === "all"
            ? t("portfolio.range_all")
            : option === "1m"
              ? t("portfolio.range_1m")
              : option.toUpperCase()
        }
      />
      <Loaded query={query} skeleton={<Skeleton shape="chart" />}>
        {(history) =>
          history.points.length < 2 ? (
            <Caption>{t("portfolio.not_enough_history")}</Caption>
          ) : (
            <>
              <BookHistory
                points={history.points}
                labels={{
                  injected: t("portfolio.series_injected"),
                  value: t("portfolio.hist_value"),
                  profit: t("portfolio.series_value_profit"),
                  loss: t("portfolio.series_value_loss"),
                  pnl: t("portfolio.hist_pnl"),
                }}
                money={(value, signed) => money(value, { signed }) ?? ""}
                axisMoney={(value) => axisMoney(value) ?? ""}
                percent={(value) => percent(value, { lang, signed: true }) ?? ""}
                formatDate={formatDate}
                formatDay={formatDay}
              />
              <Caption>
                {t("portfolio.hist_note_injected")} {t("portfolio.hist_span_hint")}
              </Caption>
              <MissingPrices tickers={history.missing} />
            </>
          )
        }
      </Loaded>
    </Card>
  );
}
