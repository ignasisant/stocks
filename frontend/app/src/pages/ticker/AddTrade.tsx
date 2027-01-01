/**
 * Recording a buy or a sale by hand, from the page of the thing bought.
 *
 * A fund no importer reads, a broker without an export, a fill the statement
 * has not caught up with: until now the chat was the only way to type one in.
 * The "More" menu offers it on any page whose kind can be held. The form
 * builds one `add` row; the server plans it (`POST /portfolio/changes/plan`)
 * and the panel shows what it does to the holding before anything is written.
 * Confirming commits that plan under its token, as removing a holding does,
 * and the notice that follows carries the undo.
 *
 * Beside the plan the price is held to its day's close
 * (`/ticker/{symbol}/price-check`, the chat's own test): 70.004 typed for a
 * 75 stock cannot be added: the review says why and offers only "Back", as
 * the chat refuses it. A market that cannot say (offline, throttled, no bar)
 * lets any price through — the check stops typos, it never locks the form.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type { EditPlan } from "../../api.gen";
import { calendarDay } from "../../shell/dates";
import { decimal, money, percent, price as asPrice } from "../../shell/format";
import { useT } from "../../shell/i18n";
import { MASK, amountsHidden } from "../../shell/privacy";
import { amount, numeric, numberLang, typed } from "../../shell/numbers";
import { NumberInput, type Quick } from "../../ui/NumPad";
import { Segmented } from "../../ui/Segmented";
import { SidePanel } from "../../ui/SidePanel";
import { Status } from "../../ui/Status";
import { toast } from "../../ui/toast";
import { PlanWait } from "./Removal";
import {
  checkPrice,
  commitPlan,
  dayClose,
  planTrade,
  undoChange,
  type TradeRow,
} from "./data";

export type Side = "buy" | "sell";

export type Draft = {
  side: Side;
  date: string;
  quantity: string;
  price: string;
  fee: string;
  currency: string;
};

/** What the form opens with: the holding's currency and today's price in it. */
export type TradeDefaults = {
  currency: string;
  price: number | null;
  /** Units held now, what a sale can take from; 0 with none, null while unknown. */
  held?: number | null;
};

/**
 * Listings quoted in a minor unit, and the major one a ledger row is kept in.
 * A pence price stored as pounds is a hundredfold error, so the form never
 * offers one: it converts.
 */
const MINOR: Record<string, string> = {
  GBp: "GBP",
  GBX: "GBP",
  ZAc: "ZAR",
  ILA: "ILS",
};

/**
 * The quote's currency and price as a ledger row keeps them: in the major
 * unit. Case-sensitive on purpose — "GBp" is pence, "GBP" pounds.
 */
export function majorUnit(
  currency: string | null,
  price: number | null,
): { currency: string | null; price: number | null } {
  if (!currency) return { currency: null, price };
  const major = MINOR[currency];
  if (!major) return { currency: currency.toUpperCase(), price };
  return { currency: major, price: price === null ? null : price / 100 };
}

/** The reader's local day, `YYYY-MM-DD` — not UTC's, which is tomorrow by evening in Asia. */
export function localDay(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/**
 * The days a trade is most often written down on: today and the two weekdays
 * before it, newest first. A weekend is passed over, where nothing traded.
 */
export function recentDays(today: string): string[] {
  const [year, month, day] = today.split("-").map(Number) as [number, number, number];
  const days = [today];
  for (let back = 1; days.length < 3; back++) {
    const when = new Date(year, month - 1, day - back);
    if (when.getDay() % 6) days.push(localDay(when));
  }
  return days;
}

/** A price as the field takes it: a coin's below 1 keeps the decimals it lives on. */
const priceText = (price: number) => typed(price, price < 1 ? 10 : 4);

/** The close of the day in the form: being asked for, known, or nobody could say. */
export type DayPrice = { state: "asking" } | { state: "known"; price: number } | null;

/** The date wheel fires at every notch on the way to the day it stops on. */
const SETTLE_MS = 250;

/** A share or unit count with the decimals it has, six at most: 16,16135, not 16,16. */
export function count(n: number): string {
  const rounded = +n.toFixed(6);
  const places = String(rounded).split(".")[1]?.length ?? 0;
  return decimal(rounded, { digits: places });
}

/**
 * The ledger row the draft stands for, or null while it cannot be one: a day
 * that is not a date or is in the future, a quantity that is not above zero,
 * a price or a fee that is not a number. An empty fee is zero.
 */
export function tradeRow(ticker: string, draft: Draft, today: string): TradeRow | null {
  const quantity = amount(draft.quantity);
  const price = amount(draft.price);
  const fee = draft.fee.trim() === "" ? 0 : amount(draft.fee);
  const currency = draft.currency.trim().toUpperCase();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.date) || draft.date > today) return null;
  if (!(quantity > 0) || !(price >= 0) || !(fee >= 0)) return null;
  if (!/^[A-Z]{3}$/.test(currency)) return null;
  return {
    date: draft.date,
    ticker,
    action: draft.side,
    quantity,
    price,
    currency,
    fee,
    note: "",
  };
}

/** What a sale can take from, as the form says it; null for a buy or an unknown holding. */
export type SellLimit = {
  held: number;
  /** The draft is dated today, so the holding is exactly what it sells from. */
  now: boolean;
  /** More than is held today: the form refuses it. */
  over: boolean;
};

/**
 * The holding is today's, so only a sale dated today is held to it. An earlier
 * one may sell what has since gone: the plan replays the book and decides.
 */
export function sellLimit(
  draft: Draft,
  held: number | null | undefined,
  today: string,
): SellLimit | null {
  if (draft.side !== "sell" || held == null) return null;
  const now = draft.date === today;
  // The server's own slack (`portfolio.edits`), so "all" is never "too much".
  return { held, now, over: now && amount(draft.quantity) > held + 1e-6 };
}

type Stage =
  | { state: "form" }
  | { state: "planning" }
  | { state: "failed" }
  | { state: "planned"; plan: EditPlan };

/**
 * The "Add a trade" row and its panel. `defaults` is null where nothing can be
 * held — an index — and the menu then offers nothing.
 */
export function useTradeEntry(
  ticker: string,
  defaults: TradeDefaults | null,
  onChanged: () => void,
) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [stage, setStage] = useState<Stage>({ state: "form" });
  const [busy, setBusy] = useState(false);
  /** The day's close a reviewed price is nowhere near; null while it fits or nobody could say. */
  const [offClose, setOffClose] = useState<number | null>(null);

  useEffect(() => setOpen(false), [ticker]);

  const asked = useRef(0);
  const today = localDay();

  // The price the form itself wrote. While the field still holds it the price
  // follows the day; once the reader has typed theirs, it is only offered.
  const filled = useRef("");
  const [dayPrice, setDayPrice] = useState<DayPrice>(null);
  const day = open ? draft?.date : undefined;
  const code = open ? draft?.currency : undefined;
  // As it stood when the form opened: a tick under a trade being reviewed
  // would book a price nobody read.
  const [opened, setOpened] = useState<TradeDefaults | null>(null);
  const now = opened?.price ?? null;
  const base = opened?.currency;
  useEffect(() => {
    if (!day || !code) return;
    const fill = (price: number | null) => {
      const text = price === null ? "" : priceText(price);
      const was = filled.current;
      filled.current = text;
      setDraft((held) =>
        held && held.price === was ? { ...held, price: text } : held,
      );
    };
    if (day === today && code === base) {
      setDayPrice(null);
      fill(now);
      return;
    }
    // Another day's price, or another currency's, is worse than none.
    fill(null);
    if (day > today || day < "1970" || !/^[A-Z]{3}$/.test(code)) {
      setDayPrice(null);
      return;
    }
    setDayPrice({ state: "asking" });
    let live = true;
    const timer = setTimeout(() => {
      dayClose(ticker, day, code)
        .catch(() => null)
        .then((price) => {
          if (!live) return;
          setDayPrice(price === null ? null : { state: "known", price });
          if (price !== null) fill(price);
        });
    }, SETTLE_MS);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [ticker, day, code, today, now, base]);
  const row = draft ? tradeRow(ticker, draft, today) : null;

  const show = useCallback(() => {
    if (!defaults) return;
    asked.current++;
    setOpened(defaults);
    filled.current = defaults.price === null ? "" : priceText(defaults.price);
    setDraft({
      side: "buy",
      date: localDay(),
      quantity: "",
      price: filled.current,
      fee: "",
      currency: defaults.currency,
    });
    setStage({ state: "form" });
    setOpen(true);
  }, [defaults]);

  const close = useCallback(() => {
    asked.current++;
    setOpen(false);
  }, []);

  const review = (next: TradeRow) => {
    const seq = ++asked.current;
    setStage({ state: "planning" });
    setOffClose(null);
    // Both before the review shows, or confirm would flash before the refusal.
    // The check is bounded server-side, and a failed one is no answer.
    const check = next.price > 0 ? checkPrice(next).catch(() => null) : null;
    Promise.all([planTrade(next), check]).then(
      ([plan, priced]) => {
        if (seq !== asked.current) return;
        setOffClose(priced?.fits === false ? (priced.close ?? null) : null);
        setStage({ state: "planned", plan });
      },
      () => seq === asked.current && setStage({ state: "failed" }),
    );
  };

  const undo = (changeId: number) =>
    undoChange(changeId).then(onChanged, () => toast.bad(t("common.failed")));

  const confirm = (plan: EditPlan, done: TradeRow) => {
    setBusy(true);
    const summary = t(
      done.action === "buy" ? "ticker.trade_summary_buy" : "ticker.trade_summary_sell",
      {
        quantity: count(done.quantity),
        ticker,
        price: asPrice(done.price, { currency: done.currency, digits: 2 }),
        date: done.date,
      },
    );
    commitPlan(plan, summary)
      .then(
        (change) => {
          setOpen(false);
          toast.ok(summary, {
            action: {
              label: t("ticker.split_undo"),
              onClick: () => void undo(change.id),
            },
          });
          onChanged();
        },
        () => {
          // Most often the book moved since the plan (409): plan it again.
          toast.bad(t("ticker.trade_failed"));
          review(done);
        },
      )
      .finally(() => setBusy(false));
  };

  const title = t("ticker.trade_title");
  const panel =
    open && draft ? (
      <SidePanel label={title} onClose={close} className="tk-trade">
        {stage.state === "form" ? (
          <TradeForm
            draft={draft}
            defaults={defaults}
            dayPrice={dayPrice}
            today={today}
            ready={row !== null}
            onDraft={setDraft}
            onReview={() => row && review(row)}
            onCancel={close}
          />
        ) : stage.state === "planning" ? (
          <PlanWait />
        ) : stage.state === "failed" ? (
          <div className="tk-remove-body">
            <p className="tk-remove-bad">{t("common.failed")}</p>
            <div className="tk-remove-actions">
              <button
                type="button"
                className="ag-btn"
                onClick={() => setStage({ state: "form" })}
              >
                {t("ticker.trade_back")}
              </button>
            </div>
          </div>
        ) : (
          <TradePlan
            plan={stage.plan}
            off={
              offClose !== null && row
                ? t("ticker.trade_price_off", {
                    ticker,
                    price: asPrice(row.price, { currency: row.currency, digits: 2 }),
                    date: calendarDay(row.date),
                    close: asPrice(offClose, { currency: row.currency, digits: 2 }),
                  })
                : null
            }
            busy={busy}
            onConfirm={() => row && confirm(stage.plan, row)}
            onBack={() => {
              asked.current++;
              setStage({ state: "form" });
            }}
          />
        )}
      </SidePanel>
    ) : null;

  return { offered: defaults !== null, label: title, open: show, panel };
}

export function TradeForm({
  draft,
  defaults = null,
  dayPrice = null,
  today,
  ready,
  onDraft,
  onReview,
  onCancel,
}: {
  draft: Draft;
  /** What the number pad can offer: the holding to sell, the price of now. */
  defaults?: TradeDefaults | null;
  /** The close of the draft's day, when that day is not today. */
  dayPrice?: DayPrice;
  today: string;
  ready: boolean;
  onDraft: (next: Draft) => void;
  onReview: () => void;
  onCancel: () => void;
}) {
  const t = useT();
  const set = (field: keyof Draft, value: string) =>
    onDraft({ ...draft, [field]: value });
  const enter = (field: "quantity" | "price" | "fee") => (value: string) => {
    if (numeric(value)) set(field, value);
  };
  const quantity = amount(draft.quantity);
  const price = amount(draft.price);
  const total = quantity > 0 && price >= 0 ? quantity * price : null;
  const currency = draft.currency.trim().toUpperCase();
  const limit = sellLimit(draft, defaults?.held, today);
  const held = limit?.held ?? 0;
  const units = amountsHidden() ? MASK : count(held);
  const parts: Quick[] =
    held > 0
      ? [
          { label: percent(0.25, { digits: 0 }), text: typed(held / 4) },
          { label: t("ticker.trade_half"), text: typed(held / 2) },
          { label: t("ticker.trade_all"), text: typed(held) },
        ]
      : [];
  // Only on the day and in the currency the price of now belongs to; on any
  // other, that day's close.
  const closed = dayPrice?.state === "known" ? priceText(dayPrice.price) : null;
  const priced: Quick[] =
    closed !== null
      ? [{ label: t("ticker.trade_close"), text: closed }]
      : defaults?.price && draft.date === today && currency === defaults.currency
        ? [{ label: t("ticker.trade_now"), text: priceText(defaults.price) }]
        : [];
  const weekday = (iso: string) =>
    new Date(`${iso}T12:00`).toLocaleDateString(numberLang(), { weekday: "long" });
  const yesterday = localDay(new Date(new Date(`${today}T12:00`).getTime() - 864e5));
  const dayLabel = (iso: string) =>
    iso === today
      ? t("ticker.trade_today")
      : iso === yesterday
        ? t("ticker.trade_yesterday")
        : weekday(iso);

  return (
    <form
      className="tk-trade-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (ready && !limit?.over) onReview();
      }}
    >
      <Segmented<Side>
        items={[
          { id: "buy", label: t("ticker.trade_buy") },
          { id: "sell", label: t("ticker.trade_sell") },
        ]}
        value={draft.side}
        onPick={(side) => onDraft({ ...draft, side })}
        label={t("ticker.trade_side")}
      />
      <div className="tk-trade-field">
        <label className="tk-trade-field">
          <span>{t("ticker.trade_date")}</span>
          <input
            className="tk-field"
            type="date"
            max={today}
            value={draft.date}
            onChange={(event) => set("date", event.target.value)}
          />
        </label>
        <div className="tk-trade-days" role="group" aria-label={t("ticker.trade_days")}>
          {recentDays(today).map((iso) => (
            <button
              key={iso}
              type="button"
              className="tk-trade-day"
              aria-pressed={draft.date === iso}
              onClick={() => set("date", iso)}
            >
              {dayLabel(iso)}
            </button>
          ))}
        </div>
      </div>
      <div className="tk-trade-field">
        <label className="tk-trade-field">
          <span>{t("ticker.trade_quantity")}</span>
          <NumberInput
            className="tk-field"
            enterKeyHint="next"
            quick={parts}
            aria-invalid={limit?.over || undefined}
            aria-describedby={limit ? "tk-trade-held" : undefined}
            value={draft.quantity}
            onChange={(event) => enter("quantity")(event.target.value)}
          />
        </label>
        {limit ? (
          <p
            id="tk-trade-held"
            className={limit.over ? "tk-trade-held tk-is-red" : "tk-trade-held"}
            aria-live="polite"
          >
            {held > 0
              ? t(
                  limit.over
                    ? "ticker.trade_over"
                    : limit.now
                      ? "ticker.trade_have"
                      : "ticker.trade_have_today",
                  { units },
                )
              : t("ticker.trade_have_none")}
          </p>
        ) : null}
        {parts.length ? (
          <div
            className="tk-trade-parts"
            role="group"
            aria-label={t("ticker.trade_parts")}
          >
            {parts.map((part) => (
              <button
                key={part.label}
                type="button"
                className="tk-trade-day"
                aria-pressed={draft.quantity === part.text}
                onClick={() => set("quantity", part.text)}
              >
                {part.label}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      <div className="tk-trade-pair">
        <label className="tk-trade-field">
          <span>{t("ticker.trade_price")}</span>
          <NumberInput
            className="tk-field"
            enterKeyHint="next"
            quick={priced}
            aria-describedby="tk-trade-price-help"
            value={draft.price}
            onChange={(event) => enter("price")(event.target.value)}
          />
        </label>
        <label className="tk-trade-field tk-trade-ccy">
          <span>{t("ticker.trade_currency")}</span>
          <input
            className="tk-field"
            autoComplete="off"
            autoCapitalize="characters"
            maxLength={3}
            value={draft.currency}
            onChange={(event) =>
              set("currency", event.target.value.replace(/[^a-z]/gi, "").toUpperCase())
            }
          />
        </label>
      </div>
      <p id="tk-trade-price-help" className="tk-muted tk-trade-help" aria-live="polite">
        {dayPrice?.state === "asking" ? (
          t("ticker.trade_close_asking")
        ) : closed === null ? (
          t("ticker.trade_price_help")
        ) : draft.price === closed ? (
          t("ticker.trade_close_filled", { date: calendarDay(draft.date) })
        ) : (
          <button
            type="button"
            className="tk-trade-use"
            onClick={() => set("price", closed)}
          >
            {t("ticker.trade_close_use", { price: `${closed} ${currency}` })}
          </button>
        )}
      </p>
      <label className="tk-trade-field">
        <span>{t("ticker.trade_fee")}</span>
        <NumberInput
          className="tk-field"
          enterKeyHint="done"
          placeholder="0"
          value={draft.fee}
          onChange={(event) => enter("fee")(event.target.value)}
        />
      </label>
      {total !== null && /^[A-Z]{3}$/.test(currency) ? (
        <p className="tk-trade-total">
          {t("ticker.trade_total", { total: asPrice(total, { currency, digits: 2 }) })}
        </p>
      ) : null}
      <div className="tk-remove-actions">
        <button
          type="submit"
          className="ag-btn ag-btn-cta"
          disabled={!ready || limit?.over}
        >
          {t("ticker.trade_review")}
        </button>
        <button type="button" className="ag-btn" onClick={onCancel}>
          {t("common.cancel")}
        </button>
      </div>
    </form>
  );
}

export function TradePlan({
  plan,
  off = null,
  busy,
  onConfirm,
  onBack,
}: {
  plan: EditPlan;
  /** Why the price does not fit its day, worded; null when it fits. Blocks confirm. */
  off?: string | null;
  busy: boolean;
  onConfirm: () => void;
  onBack: () => void;
}) {
  const t = useT();
  const held = (n: number) => (amountsHidden() ? MASK : count(n));
  return (
    <div className="tk-remove-body">
      {off ? (
        <p className="tk-trade-off" role="alert">
          {off}
        </p>
      ) : null}
      {plan.effects.length ? (
        <ul className="tk-remove-shifts">
          {plan.effects.map((effect) => (
            <li key={`${effect.ticker}-${effect.currency}`}>
              {t("ticker.trade_held", {
                before: held(effect.held_before),
                after: held(effect.held_after),
              })}
              <br />
              {t("ticker.trade_cost", {
                before: money(effect.cost_before, {
                  currency: effect.currency,
                  digits: 2,
                }),
                after: money(effect.cost_after, {
                  currency: effect.currency,
                  digits: 2,
                }),
              })}
            </li>
          ))}
        </ul>
      ) : null}
      {off ? null : plan.ok ? (
        <p className="tk-muted">{t("ticker.trade_help")}</p>
      ) : (
        <div className="tk-remove-bad" role="alert">
          <p>{t("ticker.trade_blocked")}</p>
          <ul>
            {plan.problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
      )}
      <div className="tk-remove-actions">
        {plan.ok && !off ? (
          <button
            type="button"
            className="ag-btn ag-btn-cta"
            disabled={busy}
            onClick={onConfirm}
          >
            {t("ticker.trade_confirm")}
          </button>
        ) : null}
        <button type="button" className="ag-btn" disabled={busy} onClick={onBack}>
          {t("ticker.trade_back")}
        </button>
      </div>
      {busy ? <Status label={t("ticker.trade_working")} /> : null}
    </div>
  );
}
