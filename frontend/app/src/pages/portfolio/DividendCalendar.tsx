/**
 * The next twelve months of dividends, month by month and payer by payer.
 *
 * Built server-side from each holding's last twelve months of payments on
 * today's shares, with the ex-dates the companies already announced standing
 * in for the nearest of them. A month is the ex-dividend month — the cash lands
 * weeks later on a pay date nobody here knows — and a month any of whose
 * payments rests on last year's schedule is marked estimated, never drawn as a
 * date. With no per-share history to be had, the same card is built from the
 * receipts the ledger booked, and says so.
 */

import { useLang, useT } from "../../shell/i18n";
import { moneyIn } from "../../shell/format";
import { seriesColors } from "../../shell/theme";
import { TickerCell } from "../../shell/tickers";
import type { DividendMonth } from "./api";
import { Caption, Card, Info, Warn } from "./ui";

/** "2026-03" as a short month in the reader's language, the year only in January and at the start. */
export function monthLabel(month: string, lang: string, withYear: boolean): string {
  const [year, mon] = month.split("-").map(Number);
  if (!year || !mon) return month;
  return new Intl.DateTimeFormat(lang, {
    month: "short",
    ...(withYear ? { year: "2-digit" } : {}),
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, mon - 1, 1)));
}

/** Each payer keeps one hue across every month, biggest annual payer first. */
export function payerHues(calendar: DividendMonth[]): Record<string, string> {
  const annual = new Map<string, number>();
  for (const month of calendar) {
    for (const payer of month.payers) {
      annual.set(payer.ticker, (annual.get(payer.ticker) ?? 0) + payer.amount);
    }
  }
  const ordered = [...annual.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([name]) => name);
  return seriesColors(ordered);
}

export default function DividendCalendar({
  calendar,
  source,
  unavailable,
  base,
}: {
  calendar: DividendMonth[];
  source: string | null;
  /** The entitlement pass never ran: the empty calendar is not "nothing due". */
  unavailable: boolean;
  base: string;
}) {
  const t = useT();
  const lang = useLang();
  const whole = moneyIn(lang, base);
  // A small payer would round to "0 €": cents until the amount reads whole.
  const money = (value: number) =>
    whole(value, Math.abs(value) < 10 ? { digits: 2 } : undefined);

  if (!calendar.length) {
    return (
      <Card title={t("portfolio.div_cal_title")}>
        {unavailable ? (
          <Warn>{t("portfolio.div_cal_unavailable")}</Warn>
        ) : (
          <Info>{t("portfolio.div_cal_none")}</Info>
        )}
      </Card>
    );
  }

  const hues = payerHues(calendar);
  const scale = Math.max(1e-9, ...calendar.map((month) => month.total));
  const ledger = source === "ledger";

  return (
    <Card title={t("portfolio.div_cal_title")} sub={t("portfolio.div_cal_sub")}>
      {ledger ? <Warn>{t("portfolio.div_cal_ledger")}</Warn> : null}
      <ul className="pf-cal">
        {calendar.map((month, index) => {
          const newYear = month.month.endsWith("-01");
          return (
            <li key={month.month} className="pf-cal-row">
              <span className="pf-cal-month">
                {monthLabel(month.month, lang, index === 0 || newYear)}
              </span>
              <span className="pf-cal-track" aria-hidden="true">
                {month.total > 0 ? (
                  <span
                    className={`pf-cal-bar${month.estimated ? " pf-cal-bar-est" : ""}`}
                    style={{ inlineSize: `${(month.total / scale) * 100}%` }}
                  >
                    {month.payers.map((payer) => (
                      <i
                        key={payer.ticker}
                        style={{
                          flexGrow: payer.amount,
                          background: hues[payer.ticker],
                        }}
                      />
                    ))}
                  </span>
                ) : null}
              </span>
              <span className="pf-cal-total">
                {month.total > 0 ? money(month.total) : t("portfolio.div_cal_nothing")}
                {month.total > 0 && !ledger ? (
                  <small className="pf-muted">
                    {month.estimated
                      ? t("portfolio.div_cal_estimated")
                      : t("portfolio.div_cal_announced")}
                  </small>
                ) : null}
              </span>
              {month.payers.length ? (
                <ul className="pf-cal-payers">
                  {month.payers.map((payer) => (
                    <li key={payer.ticker}>
                      <i
                        style={{ background: hues[payer.ticker] }}
                        aria-hidden="true"
                      />
                      <TickerCell className="pf-ticker" ticker={payer.ticker} />
                      <span className="pf-muted">{money(payer.amount)}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          );
        })}
      </ul>
      <Caption>
        {t(ledger ? "portfolio.div_cal_caption_ledger" : "portfolio.div_cal_caption")}
      </Caption>
    </Card>
  );
}
