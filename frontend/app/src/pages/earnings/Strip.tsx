/**
 * The next seven days, in one strip over the calendar: what lands, when, and
 * how much of the book it is.
 *
 * It replaces the amber "N reports inside a week" line. A count says there is
 * something to look at; this says what, on which day, and what share of the
 * book the reporting names carry, so a reader can tell a quiet week from the
 * one where a fifth of the portfolio prints. Every row is a button that opens
 * the same side panel the grid's chips do.
 *
 * Ahead first: the book's own trades and booked payouts are behind it. Past
 * prints come only when the caller passes `results` — Home does, so the latest
 * reports sit under the week coming (beat or miss, the EPS surprise, the
 * weight); the Calendar page does not, its grid already carries a chip for
 * every print.
 */

import type { ReactNode } from "react";
import { useT } from "../../shell/i18n";
import { percent } from "../../shell/format";
import { TickerCell } from "../../shell/tickers";
import type {
  CalendarDividend,
  CalendarEvent,
  CalendarResult,
  CentralBankDecision,
  EventPick,
  RepurchaseWindow,
  TaxDeadline,
} from "./data";
import { recent, weighed, weightOf, within } from "./data";
import { shortDay, tone } from "./format";
import { taxTitle } from "./Tax";

type Item = {
  tone: "earnings" | "dividends" | "tax" | "banks" | "beat" | "miss" | "printed";
  key: string;
  date: string;
  /** Soonest first; same-day items keep the order they were listed in. */
  who: ReactNode;
  what: string;
  weight: number | null;
  /** A past print's EPS surprise, in points; absent on everything else. */
  surprise?: number;
  /** Past rows reach a month back: they name the month, not the weekday. */
  past?: boolean;
  pick: EventPick;
};

export function Strip({
  events,
  dividends,
  deadlines,
  windows,
  banks,
  results,
  weights,
  onPick,
}: {
  events: CalendarEvent[];
  /** Past prints; the latest (`recent`) get a block of their own. */
  results?: CalendarResult[];
  dividends: CalendarDividend[];
  deadlines: TaxDeadline[];
  windows: RepurchaseWindow[];
  banks: CentralBankDecision[];
  weights: Record<string, number> | undefined;
  onPick: (pick: EventPick) => void;
}) {
  const t = useT();
  const prints = events.filter(
    (event) => event.date !== null && within(event.days_until),
  );
  const ex = dividends.filter((dividend) => within(dividend.days_until));

  const name = (ticker: string) => (
    <TickerCell className="earn-strip-tick" ticker={ticker} name={false}>
      {ticker}
    </TickerCell>
  );
  const items: Item[] = [
    ...prints.map((event) => ({
      tone: "earnings" as const,
      key: `print-${event.ticker}`,
      date: event.date as string,
      who: name(event.ticker),
      what: t("earnings.kind_earnings"),
      weight: weightOf(weights, event.ticker),
      pick: { kind: "print", item: event } as EventPick,
    })),
    ...ex.map((dividend) => ({
      tone: "dividends" as const,
      key: `div-${dividend.ticker}-${dividend.date}`,
      date: dividend.date,
      who: name(dividend.ticker),
      what: t("earnings.strip_exdiv"),
      weight: weightOf(weights, dividend.ticker),
      pick: { kind: "dividend", item: dividend } as EventPick,
    })),
    ...windows
      .filter((window) => within(window.days_until))
      .map((window) => ({
        tone: "tax" as const,
        key: `rebuy-${window.ticker}-${window.sell_date}`,
        date: window.date,
        who: name(window.ticker),
        what: t("earnings.strip_rebuy"),
        weight: null,
        pick: { kind: "rebuy", item: window } as EventPick,
      })),
    ...deadlines
      .filter((deadline) => within(deadline.days_until))
      .map((deadline) => ({
        tone: "tax" as const,
        key: `tax-${deadline.key}-${deadline.year}`,
        date: deadline.date,
        who: <b className="earn-strip-plain">{taxTitle(deadline, t)}</b>,
        what: t("earnings.kind_tax"),
        weight: null,
        pick: { kind: "tax", item: deadline } as EventPick,
      })),
    ...banks
      .filter((decision) => within(decision.days_until))
      .map((decision) => ({
        tone: "banks" as const,
        key: `bank-${decision.bank}-${decision.date}`,
        date: decision.date,
        who: <b className="earn-strip-plain">{t(`earnings.cb_${decision.bank}`)}</b>,
        what: t("earnings.kind_banks"),
        weight: null,
        pick: { kind: "bank", item: decision } as EventPick,
      })),
  ].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));

  // `beat` is three-valued: null is "nothing to compare", never a miss, so it
  // gets neither the verdict nor its colour. A mixed-basis print has no
  // surprise to quote either.
  const past: Item[] = recent(results ?? []).map((result) => ({
    tone: result.beat === null ? "printed" : result.beat ? "beat" : "miss",
    key: `result-${result.ticker}-${result.date}`,
    date: result.date,
    who: name(result.ticker),
    what: t(
      result.beat === null
        ? "earnings.kind_earnings"
        : result.beat
          ? "earnings.key_beat"
          : "earnings.key_miss",
    ),
    weight: weightOf(weights, result.ticker),
    surprise: result.surprise_pct ?? undefined,
    past: true,
    pick: { kind: "result", item: result },
  }));

  const share = weighed(prints, weights);
  return (
    <section className="earn-strip" aria-labelledby="earn-strip-h">
      <h2 id="earn-strip-h" className="earn-strip-h">
        {t("earnings.strip_title")}
      </h2>
      {items.length === 0 ? (
        <p className="earn-strip-sum">{t("earnings.strip_none")}</p>
      ) : (
        <>
          <p className="earn-strip-sum">
            {prints.length > 0 && (
              <b>
                {t(
                  prints.length === 1
                    ? "earnings.strip_prints_one"
                    : "earnings.strip_prints",
                  { n: prints.length },
                )}
              </b>
            )}
            {prints.length > 0 && share !== null && (
              <>
                {" "}
                {t("earnings.strip_weight", {
                  pct: percent(share, { digits: 1 }) ?? "",
                })}
              </>
            )}
            {ex.length > 0 && (
              <>
                {prints.length > 0 ? " · " : ""}
                {t(ex.length === 1 ? "earnings.strip_ex_one" : "earnings.strip_ex", {
                  n: ex.length,
                })}
              </>
            )}
          </p>
          <ul className="earn-strip-list">
            {items.map((item) => (
              <Row key={item.key} item={item} onPick={onPick} />
            ))}
          </ul>
        </>
      )}
      {past.length > 0 && (
        <>
          <h3 className="earn-strip-h earn-strip-past">
            {t("earnings.strip_past_title")}
          </h3>
          <ul className="earn-strip-list">
            {past.map((item) => (
              <Row key={item.key} item={item} onPick={onPick} />
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

/**
 * One date. The whole card opens its side panel — the button's ::after
 * stretches over it, and a chevron says so — while the symbol keeps its own
 * link to the ticker page, above the stretch.
 */
function Row({ item, onPick }: { item: Item; onPick: (pick: EventPick) => void }) {
  const t = useT();
  const day = shortDay(item.date, t);
  return (
    <li className={item.tone}>
      <span className="earn-strip-day">
        <small>
          {item.past ? t(`earnings.mon_${Number(item.date.slice(5, 7))}`) : day.weekday}
        </small>
        <b>{day.day}</b>
      </span>
      <span className="earn-strip-body">
        {item.who}
        <button
          type="button"
          className="earn-strip-what"
          onClick={() => onPick(item.pick)}
        >
          {item.what}
          {item.surprise !== undefined && (
            <>
              {" "}
              <span className={tone(item.surprise)}>
                {/* In points from the API; divided so it reads like the weight
                    beside it, "+19,2 %" in Spanish, not "+19,2%". */}
                {percent(item.surprise / 100, { digits: 1, signed: "always" })}
              </span>
            </>
          )}
          {item.weight !== null && (
            <>
              {" · "}
              <b>
                {t("earnings.strip_weighs", {
                  pct: percent(item.weight, { digits: 1 }) ?? "",
                })}
              </b>
            </>
          )}
        </button>
      </span>
      <span className="earn-strip-go" aria-hidden="true" />
    </li>
  );
}
