/**
 * The dialog a calendar chip opens: what that date is, and what it means for
 * the reader.
 *
 * A past print keeps the result overview it always opened (`ResultDetail`).
 * Every other kind gets a short card in the same modal shell — narrower,
 * because it carries a figure and a few lines rather than a breakdown:
 *
 * - an upcoming print: when, what the report contains, and a way on to the
 *   ticker;
 * - a dividend: what lands in the account. Gross is per share × shares; net
 *   takes off the withholding the book's own statements printed for the name
 *   (or its currency), and says so when they printed none rather than
 *   promising a 0% no broker charged. The base-currency figure is at the
 *   ex-date's rate once it went ex, today's while it is ahead. No ticker CTA:
 *   the reader clicked to see the cash, not to leave;
 * - a tax deadline, a buy-back window, a rate decision: the date, the rule
 *   behind it in plain words, and where to act on it if anywhere;
 * - the reader's own trade or booked payout: the ledger's figures for the
 *   day, a sell's realised gain, a payout's net of what the source country
 *   kept;
 * - a market holiday: which exchanges are shut or close early, and that an
 *   order placed then waits for the next session.
 *
 * Shared by the Earnings page and the Home screen's four-week grid, so the two
 * explain a date the same way.
 */

import type { ReactNode } from "react";
import { Link } from "../../shell/router";
import { useLang, useT } from "../../shell/i18n";
import { useTickerProfile } from "../../shell/tickers";
import { askAssistant, tickerTopic } from "../../shell/assistant";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { SidePanel } from "../../ui/SidePanel";
import { tone } from "../portfolio/format";
import type {
  CalendarDividend,
  CalendarEvent,
  CalendarPayment,
  CalendarTrade,
  CentralBankDecision,
  EventPick,
  MarketHoliday,
  RepurchaseWindow,
  TaxDeadline,
} from "./data";
import { isSoon } from "./data";
import { gainText, venueName } from "./Book";
import { cash, perShare } from "./Dividends";
import { longDate } from "./format";
import type { T } from "./format";
import { loss, rule } from "./Repurchase";
import ResultDetail from "./ResultDetail";
import { taxBody, taxTitle } from "./Tax";
import { DASH, moneyIn, percent, shares as formatShares } from "../../shell/format";

/** "Today", "in 9 days", "3 days ago" — how far the date is, in words. */
export function relative(daysUntil: number | null, t: T): string {
  if (daysUntil === null) return DASH;
  if (daysUntil === 0) return t("earnings.ev_today");
  if (daysUntil === 1) return t("earnings.ev_tomorrow");
  if (daysUntil === -1) return t("earnings.ev_yesterday");
  return daysUntil > 0
    ? t("earnings.ev_in_days", { n: daysUntil })
    : t("earnings.ev_days_ago", { n: -daysUntil });
}

// ------------------------------------------------------------------- shell

/** Logo, symbol (linked) and name over a line saying what kind of date it is. */
function TickerHead({ ticker, sub }: { ticker: string; sub: string }) {
  const profile = useTickerProfile(ticker);
  return (
    <div className="earn-modal-id">
      {profile?.logo && (
        <img className="earn-modal-logo" src={profile.logo} alt="" loading="lazy" />
      )}
      <div>
        <div className="earn-modal-name">
          <Link className="earn-ticker" page="ticker" params={{ ticker }}>
            {ticker}
          </Link>
          {profile?.name && <span>{` — ${profile.name}`}</span>}
        </div>
        <div className="earn-modal-date">{sub}</div>
      </div>
    </div>
  );
}

function PlainHead({ title, sub }: { title: string; sub: string }) {
  return (
    <div className="earn-modal-id">
      <div>
        <div className="earn-modal-name earn-ev-title">{title}</div>
        <div className="earn-modal-date">{sub}</div>
      </div>
    </div>
  );
}

/** The one figure the card is about, with what qualifies it underneath. */
function Hero({
  label,
  value,
  sub,
  tags,
}: {
  label: string;
  value: string;
  sub?: ReactNode;
  tags?: ReactNode;
}) {
  return (
    <div className="earn-ev-hero">
      <div className="earn-ev-label">{label}</div>
      <div className="earn-ev-value">{value}</div>
      {sub && <div className="earn-ev-sub">{sub}</div>}
      {tags && <div className="earn-ev-tags">{tags}</div>}
    </div>
  );
}

function Notes({ lines }: { lines: (string | null | false)[] }) {
  const shown = lines.filter((line): line is string => Boolean(line));
  if (shown.length === 0) return null;
  return (
    <div className="earn-ev-notes">
      {shown.map((line) => (
        <p key={line}>{line}</p>
      ))}
    </div>
  );
}

function Actions({ children }: { children: ReactNode }) {
  return <div className="earn-ev-actions">{children}</div>;
}

// ------------------------------------------------------------------- kinds

function PrintCard({ event, held }: { event: CalendarEvent; held: boolean }) {
  const t = useT();
  const soon = isSoon(event);
  return (
    <>
      <Hero
        label={event.date ? longDate(event.date, t) : DASH}
        value={relative(event.days_until, t)}
        tags={
          (soon || held) && (
            <>
              {soon && (
                <span className="earn-ev-tag soon">{t("earnings.ev_soon")}</span>
              )}
              {held && (
                <span className="earn-ev-tag held">{t("earnings.ev_held")}</span>
              )}
            </>
          )
        }
      />
      <Notes
        lines={[
          t("earnings.ev_print_body"),
          soon && t("earnings.ev_print_soon"),
          t("earnings.ev_print_after"),
        ]}
      />
      <Actions>
        <Link className="ag-btn" page="ticker" params={{ ticker: event.ticker }}>
          {t("earnings.ev_open", { name: event.ticker })}
        </Link>
      </Actions>
    </>
  );
}

function DividendCard({ dividend }: { dividend: CalendarDividend }) {
  const t = useT();
  const lang = useLang();
  const ahead = dividend.days_until >= 0;
  const rate = dividend.withholding;
  const gross = dividend.amount;
  const net = gross === null || rate === null ? null : gross * (1 - rate);
  const withheld = gross === null || rate === null ? null : gross * rate;
  const rateText = rate === null ? DASH : (percent(rate, { lang, digits: 0 }) ?? DASH);
  const base = dividend.base_currency;
  // A second figure only when it says something the first does not.
  const converted =
    base !== null &&
    dividend.amount_base !== null &&
    (dividend.currency ?? "").toUpperCase() !== base.toUpperCase();
  const inBase = converted
    ? moneyIn(lang, base)(dividend.amount_base! * (1 - (rate ?? 0)), { digits: 2 })
    : null;

  const basis =
    dividend.withholding_basis === "ticker"
      ? t("earnings.ev_div_basis_ticker", { ticker: dividend.ticker, pct: rateText })
      : dividend.withholding_basis === "currency"
        ? t("earnings.ev_div_basis_currency", {
            ticker: dividend.ticker,
            currency: dividend.currency ?? DASH,
            pct: rateText,
          })
        : t("earnings.ev_div_basis_none");
  const status = dividend.projected
    ? t("earnings.ev_div_projected")
    : ahead
      ? t("earnings.ev_div_next")
      : t("earnings.ev_div_past");

  return (
    <>
      <Hero
        label={t(ahead ? "earnings.ev_div_will_get" : "earnings.ev_div_got")}
        value={cash(lang, net ?? gross, dividend.currency)}
        sub={[
          rate === null
            ? t("earnings.ev_div_gross")
            : t("earnings.ev_div_net", { pct: rateText }),
          inBase &&
            t(ahead ? "earnings.ev_div_in_base_today" : "earnings.ev_div_in_base_ex", {
              amount: inBase,
            }),
        ]
          .filter(Boolean)
          .join(" · ")}
        tags={<span className="earn-ev-tag">{relative(dividend.days_until, t)}</span>}
      />
      <KpiGrid>
        <Kpi
          label={t("earnings.ev_div_per_share")}
          value={perShare(lang, dividend.per_share, dividend.currency)}
        />
        <Kpi
          label={t("earnings.ev_div_shares")}
          value={formatShares(dividend.shares, { lang }) ?? DASH}
        />
        <Kpi
          label={t("earnings.ev_div_gross_tile")}
          value={cash(lang, gross, dividend.currency)}
        />
        <Kpi
          label={t("earnings.ev_div_withheld")}
          value={withheld === null ? DASH : cash(lang, withheld, dividend.currency)}
          note={rate === null ? undefined : rateText}
        />
      </KpiGrid>
      <Notes
        lines={[
          basis,
          status,
          t(ahead ? "earnings.ev_div_rule_ahead" : "earnings.ev_div_rule_past"),
        ]}
      />
      <Actions>
        <Link className="ag-btn" page="portfolio" params={{ tab: "dividends" }}>
          {t("earnings.ev_open", { name: t("portfolio.tab_dividends") })}
        </Link>
      </Actions>
    </>
  );
}

function TaxCard({ deadline }: { deadline: TaxDeadline }) {
  const t = useT();
  const mark = deadline.approximate ? t("earnings.tax_approx_mark") : "";
  return (
    <>
      <Hero
        label={`${mark}${longDate(deadline.date, t)}`}
        value={relative(deadline.days_until, t)}
        tags={
          deadline.remind && (
            <span className="earn-ev-tag warn">{t("earnings.ev_tax_soon")}</span>
          )
        }
      />
      <Notes
        lines={[
          taxBody(deadline, t),
          deadline.approximate && t("earnings.ev_tax_approx"),
          t("earnings.ev_tax_note"),
        ]}
      />
      <Actions>
        <Link className="ag-btn" page="portfolio" params={{ tab: "tax" }}>
          {t("earnings.ev_open", { name: t("portfolio.tab_realized_tax") })}
        </Link>
      </Actions>
    </>
  );
}

function RebuyCard({ window }: { window: RepurchaseWindow }) {
  const t = useT();
  const lang = useLang();
  const words = rule(window.window, t);
  return (
    <>
      <Hero
        label={t("earnings.ev_rebuy_free", { date: longDate(window.date, t) })}
        value={relative(window.days_until, t)}
      />
      <KpiGrid>
        <Kpi
          label={t("earnings.ev_rebuy_sold")}
          value={longDate(window.sell_date, t)}
        />
        <Kpi
          label={t("earnings.ev_rebuy_loss")}
          value={loss(lang, window)}
          valueTone="down"
        />
        <Kpi label={t("earnings.ev_rebuy_rule")} value={words} />
      </KpiGrid>
      <Notes
        lines={[
          t("earnings.ev_rebuy_body", { ticker: window.ticker, rule: words }),
          t("earnings.ev_rebuy_early"),
        ]}
      />
      <Actions>
        <Link className="ag-btn" page="ticker" params={{ ticker: window.ticker }}>
          {t("earnings.ev_open", { name: window.ticker })}
        </Link>
      </Actions>
    </>
  );
}

function BankCard({ decision }: { decision: CentralBankDecision }) {
  const t = useT();
  return (
    <>
      <Hero
        label={longDate(decision.date, t)}
        value={relative(decision.days_until, t)}
      />
      <Notes
        lines={[t(`earnings.cb_${decision.bank}_title`), t("earnings.ev_bank_body")]}
      />
    </>
  );
}

function TradeCard({ trade }: { trade: CalendarTrade }) {
  const t = useT();
  const lang = useLang();
  const sell = trade.side === "sell";
  return (
    <>
      <Hero
        label={longDate(trade.date, t)}
        value={cash(lang, trade.amount, trade.currency)}
        sub={t("earnings.trade_breakdown", {
          shares: formatShares(trade.quantity, { lang }) ?? DASH,
          price: perShare(lang, trade.price, trade.currency),
        })}
        tags={<span className="earn-ev-tag">{relative(trade.days_until, t)}</span>}
      />
      <KpiGrid>
        <Kpi
          label={t("earnings.ev_trade_shares")}
          value={formatShares(trade.quantity, { lang }) ?? DASH}
        />
        <Kpi
          label={t("earnings.ev_trade_price")}
          value={perShare(lang, trade.price, trade.currency)}
        />
        <Kpi
          label={t("earnings.ev_trade_fee")}
          value={cash(lang, trade.fee, trade.currency)}
        />
        {sell && (
          <Kpi
            label={t("earnings.ev_trade_gain")}
            value={gainText(lang, trade)}
            valueTone={tone(trade.gain)}
          />
        )}
      </KpiGrid>
      <Notes
        lines={[sell && trade.gain !== null && t("earnings.ev_trade_gain_note")]}
      />
      <Actions>
        <Link className="ag-btn" page="ticker" params={{ ticker: trade.ticker }}>
          {t("earnings.ev_open", { name: trade.ticker })}
        </Link>
      </Actions>
    </>
  );
}

function PaymentCard({ payment }: { payment: CalendarPayment }) {
  const t = useT();
  const lang = useLang();
  const base = payment.base_currency;
  const converted =
    base !== null &&
    payment.net_base !== null &&
    payment.currency.toUpperCase() !== base.toUpperCase();
  return (
    <>
      <Hero
        label={t("earnings.ev_pay_got")}
        value={cash(lang, payment.net, payment.currency)}
        sub={
          converted
            ? t("earnings.ev_pay_in_base", {
                amount: moneyIn(lang, base!)(payment.net_base, { digits: 2 }) ?? DASH,
              })
            : undefined
        }
        tags={<span className="earn-ev-tag">{relative(payment.days_until, t)}</span>}
      />
      <KpiGrid>
        <Kpi
          label={t("earnings.ev_div_gross_tile")}
          value={cash(lang, payment.gross, payment.currency)}
        />
        <Kpi
          label={t("earnings.ev_div_withheld")}
          value={cash(lang, payment.withheld, payment.currency)}
        />
      </KpiGrid>
      <Notes
        lines={[
          t("earnings.ev_pay_body"),
          payment.capital && t("earnings.ev_pay_capital_note"),
        ]}
      />
      <Actions>
        <Link className="ag-btn" page="portfolio" params={{ tab: "dividends" }}>
          {t("earnings.ev_open", { name: t("portfolio.tab_dividends") })}
        </Link>
      </Actions>
    </>
  );
}

function HolidayCard({ holidays }: { holidays: MarketHoliday[] }) {
  const t = useT();
  const first = holidays[0];
  const closed = holidays.some((h) => h.kind === "closed");
  return (
    <>
      <Hero
        label={first ? longDate(first.date, t) : DASH}
        value={relative(first?.days_until ?? null, t)}
      />
      <ul className="earn-ev-venues">
        {holidays.map((holiday) => (
          <li key={holiday.venue}>
            <span className="earn-ev-venue">{venueName(holiday.venue, t)}</span>
            <span className={`earn-ev-tag${holiday.kind === "early" ? "" : " warn"}`}>
              {t(
                holiday.kind === "early"
                  ? "earnings.holiday_early"
                  : "earnings.holiday_closed",
              )}
            </span>
          </li>
        ))}
      </ul>
      <Notes
        lines={[
          closed && t("earnings.ev_holiday_body"),
          holidays.some((h) => h.kind === "early") && t("earnings.ev_holiday_early"),
        ]}
      />
    </>
  );
}

// ------------------------------------------------------------------- panel

/** What the panel's head says: the name the date belongs to, and what it is. */
export function paneHead(
  pick: Exclude<EventPick, { kind: "result" }>,
  t: T,
): ReactNode {
  switch (pick.kind) {
    case "print":
      return <TickerHead ticker={pick.item.ticker} sub={t("earnings.ev_print_kind")} />;
    case "dividend": {
      const mark = pick.item.projected ? t("earnings.tax_approx_mark") : "";
      return (
        <TickerHead
          ticker={pick.item.ticker}
          sub={`${t("earnings.ev_div_kind")} · ${t("earnings.ev_div_ex_on", {
            date: `${mark}${longDate(pick.item.date, t)}`,
          })}`}
        />
      );
    }
    case "tax":
      return (
        <PlainHead title={taxTitle(pick.item, t)} sub={t("earnings.ev_tax_kind")} />
      );
    case "rebuy":
      return <TickerHead ticker={pick.item.ticker} sub={t("earnings.ev_rebuy_kind")} />;
    case "bank":
      return (
        <PlainHead
          title={t(`earnings.ev_bank_${pick.item.bank}`)}
          sub={t("earnings.ev_bank_kind")}
        />
      );
    case "trade":
      return (
        <TickerHead
          ticker={pick.item.ticker}
          sub={t(`earnings.trade_${pick.item.side}`)}
        />
      );
    case "payment":
      return (
        <TickerHead
          ticker={pick.item.ticker}
          sub={`${t(pick.item.capital ? "earnings.pay_capital" : "earnings.pay_kind")} · ${longDate(pick.item.date, t)}`}
        />
      );
    case "holiday":
      return (
        <PlainHead
          title={t(
            pick.item.some((h) => h.kind === "closed")
              ? "earnings.ev_holiday_title"
              : "earnings.ev_holiday_title_early",
          )}
          sub={t("earnings.ev_holiday_kind")}
        />
      );
  }
}

/** The learn lesson that explains the rule behind a date, where one does. */
export function lessonFor(kind: EventPick["kind"]): string | null {
  switch (kind) {
    case "rebuy":
      return "two-month-rule";
    case "tax":
      return "tax-calendar";
    case "dividend":
    case "payment":
      return "dividends-and-withholding";
    default:
      return null;
  }
}

/** The date in a few words, for the question the assistant is handed. */
/** The subject a question on `pick` goes under: its company, or tax. */
function askTopic(pick: EventPick): string | undefined {
  const symbol = (pick.item as { ticker?: string }).ticker;
  if (symbol) return tickerTopic(symbol);
  return pick.kind === "tax" ? "tax" : undefined;
}

export function askAbout(pick: Exclude<EventPick, { kind: "result" }>, t: T): string {
  const kind = (key: string) => t(key);
  switch (pick.kind) {
    case "print":
      return `${pick.item.ticker} ${kind("earnings.ev_print_kind")} ${pick.item.date ?? ""}`;
    case "dividend":
      return `${pick.item.ticker} ${kind("earnings.ev_div_kind")} ${pick.item.date}`;
    case "tax":
      return `${taxTitle(pick.item, t)} ${pick.item.date}`;
    case "rebuy":
      return `${pick.item.ticker} ${kind("earnings.ev_rebuy_kind")} ${pick.item.date}`;
    case "bank":
      return `${t(`earnings.ev_bank_${pick.item.bank}`)} ${pick.item.date}`;
    case "trade":
      return `${pick.item.ticker} ${t(`earnings.trade_${pick.item.side}`)} ${pick.item.date}`;
    case "payment":
      return `${pick.item.ticker} ${kind("earnings.pay_kind")} ${pick.item.date}`;
    case "holiday":
      return kind("earnings.ev_holiday_kind");
  }
}

/** Ask the assistant about this date, and read the lesson behind its rule. */
function Learn({
  pick,
  onAsk,
}: {
  pick: Exclude<EventPick, { kind: "result" }>;
  onAsk: () => void;
}) {
  const t = useT();
  const lesson = lessonFor(pick.kind);
  return (
    <div className="earn-ev-learn">
      <button type="button" className="ag-btn" onClick={onAsk}>
        {t("earnings.ev_ask")}
      </button>
      {lesson && (
        <Link className="earn-ev-lesson" page="learn" params={{ lesson }}>
          {t("earnings.ev_lesson")}
        </Link>
      )}
    </div>
  );
}

/**
 * The body of the panel: one card per kind, then the way on to the assistant
 * and the lesson. Pure of the panel itself, so a test can render it where a
 * portal cannot be drawn.
 */
export function EventPane({
  pick,
  held = [],
  onAsk = () => {},
}: {
  pick: Exclude<EventPick, { kind: "result" }>;
  held?: string[];
  onAsk?: () => void;
}) {
  return (
    <>
      <Card pick={pick} held={held} />
      <Learn pick={pick} onAsk={onAsk} />
    </>
  );
}

function Card({
  pick,
  held,
}: {
  pick: Exclude<EventPick, { kind: "result" }>;
  held: string[];
}) {
  switch (pick.kind) {
    case "print":
      return <PrintCard event={pick.item} held={held.includes(pick.item.ticker)} />;
    case "dividend":
      return <DividendCard dividend={pick.item} />;
    case "tax":
      return <TaxCard deadline={pick.item} />;
    case "rebuy":
      return <RebuyCard window={pick.item} />;
    case "bank":
      return <BankCard decision={pick.item} />;
    case "trade":
      return <TradeCard trade={pick.item} />;
    case "payment":
      return <PaymentCard payment={pick.item} />;
    case "holiday":
      return <HolidayCard holidays={pick.item} />;
  }
}

export default function EventDetail({
  pick,
  held = [],
  onClose,
}: {
  pick: EventPick;
  /** The Portfolio group, so an upcoming print can say the reader owns it. */
  held?: string[];
  onClose: () => void;
}) {
  const t = useT();
  if (pick.kind === "result")
    return (
      <ResultDetail
        ticker={pick.item.ticker}
        date={pick.item.date}
        result={pick.item}
        onClose={onClose}
      />
    );
  return (
    <SidePanel
      label={t("earnings.ev_dialog")}
      head={paneHead(pick, t)}
      onClose={onClose}
      className="earn-ev"
    >
      <EventPane
        pick={pick}
        held={held}
        onAsk={() => {
          askAssistant(t("earnings.ev_ask_prompt", { what: askAbout(pick, t) }), {
            topic: askTopic(pick),
          });
          onClose();
        }}
      />
    </SidePanel>
  );
}
