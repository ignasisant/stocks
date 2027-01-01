/**
 * "Before the year closes": the open positions under their cost whose sale
 * would lower this year's bill, off the same engine as the chat's harvest
 * skill. A lazy second request — it needs today's prices for every holding,
 * which the realized report above never does — and it never takes the tab down.
 */

import { get } from "../../shell/api";
import { useApi } from "../../shell/useApi";
import { useLang, useT } from "../../shell/i18n";
import { moneyIn, shares as formatShares } from "../../shell/format";
import { calendarDay } from "../../shell/dates";
import { TickerCell } from "../../shell/tickers";
import { Skeleton } from "../../shell/Layout";
import { Caption, Card, Figure } from "./ui";

export type HarvestCandidate = {
  ticker: string;
  shares: number;
  loss: number;
  saving: number;
  blocked: number;
  free: boolean;
  caution: boolean;
};

export type HarvestData = {
  candidates: HarvestCandidate[];
  gains: number;
  losses: number;
  tax: number;
  tax_all: number;
  carry: number;
  saving: number;
  currency: string;
  year: string;
  window: string;
  clear: string;
  crypto_clear: string;
};

/** Candidates that would change the bill, biggest saving first. */
export function worthSelling(data: HarvestData): HarvestCandidate[] {
  return [...data.candidates].sort((a, b) => b.saving - a.saving);
}

export default function Harvest() {
  const t = useT();
  const lang = useLang();
  const query = useApi(() => get<HarvestData | null>("/portfolio/tax/harvest"), []);
  if (query.state === "loading") return <Skeleton rows={3} />;
  if (query.state !== "loaded" || !query.data) return null;
  const data = query.data;
  const rows = worthSelling(data);
  if (!rows.length) return null;
  const money = moneyIn(lang, data.currency);
  return (
    <Card title={t("portfolio.harvest_title")} sub={t("portfolio.harvest_sub")}>
      <p className="pf-answer-line">
        {t(
          rows.length === 1
            ? "portfolio.harvest_answer_one"
            : "portfolio.harvest_answer",
          { saving: money(Math.max(data.saving, 0)) ?? "", n: rows.length },
        )}
      </p>
      <ul className="pf-harvest">
        {rows.map((row) => (
          <li key={row.ticker}>
            <TickerCell ticker={row.ticker} name={false} className="pf-ticker" />
            {/* A bare "15" beside a ticker and a loss read as anything. */}
            <span className="pf-muted">
              {t(
                row.shares === 1
                  ? "portfolio.harvest_shares_one"
                  : "portfolio.harvest_shares",
                {
                  n: formatShares(row.shares, { lang }) ?? "",
                },
              )}
            </span>
            <Figure value={money(row.loss, { signed: true })} />
            <span className="pf-muted">
              {row.blocked > 0
                ? t("portfolio.harvest_blocked", { value: money(row.blocked) ?? "" })
                : row.free
                  ? t("portfolio.harvest_free")
                  : t("portfolio.harvest_saves", {
                      value: money(Math.max(row.saving, 0)) ?? "",
                    })}
              {row.caution ? ` · ${t("portfolio.harvest_caution")}` : ""}
            </span>
          </li>
        ))}
      </ul>
      <Caption>
        {t("portfolio.harvest_note")}
        {data.window && data.clear && rows.some((row) => !row.free && !row.caution)
          ? ` ${t("portfolio.harvest_window", { date: calendarDay(data.clear, lang) })}`
          : ""}
        {data.crypto_clear
          ? ` ${t("portfolio.harvest_window_crypto", { date: calendarDay(data.crypto_clear, lang) })}`
          : ""}
      </Caption>
    </Card>
  );
}
