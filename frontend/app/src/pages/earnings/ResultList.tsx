/**
 * The flat view: what is coming, week by week (`Agenda`), then the reader's
 * own trades and payouts — facts off the statements, so ahead of the ex-date
 * estimates — the dividends that already went ex, and what already printed.
 *
 * The phone default, and the reason the grid is not the only view — seven
 * columns at 390px squeeze a day cell to about 55px and the chips ellipsize to
 * nothing. Two plain tables say the same thing with the numbers left legible.
 */

import { useState } from "react";
import { useT } from "../../shell/i18n";
import Agenda from "./Agenda";
import { BookList } from "./Book";
import type {
  CalendarDividend,
  CalendarEvent,
  CalendarPayment,
  CalendarResult,
  CalendarTrade,
  CentralBankDecision,
  MarketHoliday,
  RepurchaseWindow,
  TaxDeadline,
} from "./data";
import { DividendTable } from "./Dividends";
import { longDate, plain, tone } from "./format";
import { TickerCell, useTickerProfile } from "../../shell/tickers";
import { DenseRows, Responsive } from "../../ui/Rows";
import { Fold } from "../../ui/Fold";
import { DASH, decimal, percent } from "../../shell/format";

/**
 * Logo, symbol and — under it — the company's name. The name rides the same
 * batched profile lookup the logo does, so it costs nothing extra, and it is
 * simply absent while no catalog knows it rather than a placeholder.
 */
function Ticker({ ticker }: { ticker: string }) {
  const profile = useTickerProfile(ticker);
  return (
    <>
      <TickerCell className="earn-ticker" ticker={ticker}>
        {ticker}
      </TickerCell>
      {profile?.name && <div className="earn-name">{profile.name}</div>}
    </>
  );
}

/** Past prints shown before "show more": the latest are the ones worth a look. */
const PAST_ROWS = 8;

function Past({ all }: { all: CalendarResult[] }) {
  const t = useT();
  const [cap, setCap] = useState(PAST_ROWS);
  const results = all.slice(0, cap);
  return (
    <section className="earn-block">
      <Fold
        id="earn-past"
        head={<h2 className="earn-h2">{plain(t("earnings.past_results"))}</h2>}
      >
        <Responsive
          wide={
            <table className="earn-table">
              <thead>
                <tr>
                  <th className="left">{t("earnings.list_col_ticker")}</th>
                  <th className="left">{t("earnings.list_col_date")}</th>
                  <th>{t("earnings.list_col_eps_est")}</th>
                  <th>{t("earnings.list_col_reported")}</th>
                  <th>{t("earnings.list_col_surprise")}</th>
                </tr>
              </thead>
              <tbody>
                {results.map((result) => (
                  <tr key={`${result.ticker}-${result.date}`}>
                    <td className="left">
                      <Ticker ticker={result.ticker} />
                    </td>
                    <td className="left">{longDate(result.date, t)}</td>
                    <td>{decimal(result.eps_estimate, { digits: 2 }) ?? DASH}</td>
                    <td>{decimal(result.reported_eps, { digits: 2 }) ?? DASH}</td>
                    {/* Coloured by the surprise itself, not by `beat`: a result with
                  nothing to compare has no colour to be given. */}
                    <td className={tone(result.surprise_pct)}>
                      {percent(result.surprise_pct, {
                        digits: 1,
                        signed: "always",
                        points: true,
                      }) ?? DASH}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          }
          narrow={
            <DenseRows
              rows={results}
              rowKey={(result) => `${result.ticker}-${result.date}`}
              spec={{
                ticker: (result) => result.ticker,
                value: (result) => decimal(result.reported_eps, { digits: 2 }) ?? DASH,
                delta: (result) => (
                  <span className={tone(result.surprise_pct)}>
                    {percent(result.surprise_pct, {
                      digits: 1,
                      signed: "always",
                      points: true,
                    }) ?? DASH}
                  </span>
                ),
                sub: (result) => [
                  longDate(result.date, t),
                  `${t("earnings.list_col_eps_est")} ${decimal(result.eps_estimate, { digits: 2 }) ?? DASH}`,
                ],
              }}
            />
          }
        />
        {all.length > cap && (
          <button
            type="button"
            className="ag-btn earn-show-more"
            onClick={() => setCap(cap + PAST_ROWS)}
          >
            {t("earnings.show_more_results")}
          </button>
        )}
      </Fold>
    </section>
  );
}

/**
 * The folds that follow either view: the reader's own trades and payouts, the
 * dividends that already went ex, what already printed. The list puts them under
 * its agenda and the grid under its month — one set, so a view never has a
 * section the other lacks.
 */
export function Folds({
  results,
  dividends,
  trades,
  payments,
}: {
  results: CalendarResult[];
  dividends: CalendarDividend[];
  trades: CalendarTrade[];
  payments: CalendarPayment[];
}) {
  return (
    <>
      <BookList trades={trades} payments={payments} />
      <DividendTable dividends={dividends.filter((d) => d.days_until < 0)} />
      {results.length > 0 && <Past all={results} />}
    </>
  );
}

export default function ResultList({
  events,
  results,
  deadlines,
  windows,
  banks,
  dividends,
  trades,
  payments,
  holidays,
  weights,
}: {
  events: CalendarEvent[];
  results: CalendarResult[];
  deadlines: TaxDeadline[];
  windows: RepurchaseWindow[];
  banks: CentralBankDecision[];
  dividends: CalendarDividend[];
  trades: CalendarTrade[];
  payments: CalendarPayment[];
  holidays: MarketHoliday[];
  weights?: Record<string, number>;
}) {
  return (
    <>
      <Agenda
        events={events}
        deadlines={deadlines}
        windows={windows}
        banks={banks}
        dividends={dividends}
        holidays={holidays}
        weights={weights}
      />
      <Folds
        results={results}
        dividends={dividends}
        trades={trades}
        payments={payments}
      />
    </>
  );
}
