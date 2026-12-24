/**
 * Two or three positions typed from memory: a way in without a statement.
 *
 * Enough for the app to have something to work with, and no more is claimed of
 * it: each row is one purchase at the price the reader remembers, and the day
 * is looked up from that price rather than asked, because nobody remembers it.
 * Where the price says no day (another currency, a price never on the board)
 * the day is asked for that row alone, never made up. The rows are tagged
 * (`STARTER`), and the statement that covers them takes their place.
 */

import { useState } from "react";
import type { FormEvent } from "react";
import { useT } from "../../shell/i18n";
import { useCurrency } from "../../shell/session";
import { Status } from "../../ui/Status";
import { buyDates, commit, note } from "./api";
import type { Preview, Result, Row } from "./api";
import { Company } from "./Company";
import { MIN_DAY, priceOf } from "./dating";
import { Amount, Day, Priced } from "./Fields";
import { Glyph } from "./Glyph";
import { Step } from "./Step";
import { useVocabulary } from "./text";
import { STARTER, currenciesFor, currencyOf, draftProblem, rowOf } from "./typed";
import type { Draft } from "./typed";
import { NO_WIPE } from "./Wipe";

type Line = Draft & { id: number; asksDay: boolean };

/** Past this a statement is quicker, and typing is where mistakes come from. */
const MOST = 20;

/** The rows as a lot of their own: no file, no broker, nothing to review. */
const lotOf = (rows: Row[]): Preview => ({
  platform: "",
  label: "",
  kind: "trades",
  unavailable: false,
  filename: "typed",
  digest: "",
  importable: rows,
  rejected: [],
  duplicates: 0,
  skipped: [],
  broker: "",
  needs_broker: false,
});

export function Manual({
  onBack,
  onCommitted,
}: {
  onBack: () => void;
  onCommitted: (result: Result, sent: Row[]) => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const base = useCurrency();
  const blank = (id: number): Line => ({
    id,
    ticker: "",
    action: "buy",
    date: "",
    quantity: "",
    price: "",
    currency: base,
    asksDay: false,
  });
  const [lines, setLines] = useState<Line[]>(() => [blank(1)]);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const change = (id: number, patch: Partial<Line>) => {
    setProblem(null);
    setLines((prior) => prior.map((l) => (l.id === id ? { ...l, ...patch } : l)));
  };
  const empty = (line: Line) => !line.ticker && !line.quantity && !line.price;
  // The day is not the reader's to know until the price fails to say it.
  const wrong = (line: Line) =>
    draftProblem(line.asksDay ? line : { ...line, date: MIN_DAY });
  const filled = lines.filter((line) => !empty(line));
  const ready = filled.filter((line) => wrong(line) === null).length;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (filled.length === 0) return;
    const bad = filled.map(wrong).find((key) => key !== null);
    if (bad) {
      setProblem(t(bad, { min: MIN_DAY }));
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const dated = await Promise.all(filled.map(day));
      if (dated.some((line) => !line.date)) {
        const asked = new Map(dated.map((line) => [line.id, line]));
        setLines((prior) =>
          prior.map((l) => {
            const line = asked.get(l.id);
            return line ? { ...line, asksDay: line.asksDay || !line.date } : l;
          }),
        );
        setProblem(t("import.rv_type_no_day"));
        return;
      }
      const rows = dated.map((line) => rowOf(line, null, STARTER));
      const outcome = await commit(
        lotOf(rows),
        { filename: "typed", content: "", bytes: 0 },
        "manual",
        NO_WIPE,
      );
      if (outcome.ok && outcome.value.imported > 0) {
        note("typed", String(outcome.value.imported));
        onCommitted(outcome.value, rows);
      } else {
        const refused = outcome.ok ? outcome.value.rejected[0] : undefined;
        setProblem(
          refused
            ? `${refused.ticker}: ${vocab.issues(refused.issues)}`
            : t("import.commit_failed"),
        );
      }
    } catch {
      setProblem(t("import.commit_failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Step
      lede={t("import.rv_type_lede")}
      onBack={onBack}
      title={t("import.rv_type_title")}
    >
      <form className="ims-lines" noValidate onSubmit={(event) => void save(event)}>
        <ol>
          {lines.map((line, index) => (
            <li key={line.id}>
              <div className="ims-full ims-line-head">
                <Company
                  disabled={busy}
                  onChange={(ticker) =>
                    change(line.id, {
                      ticker,
                      date: "",
                      asksDay: false,
                      ...(ticker ? { currency: currencyOf(ticker, base) } : {}),
                    })
                  }
                  value={line.ticker}
                />
                {lines.length > 1 && (
                  <button
                    aria-label={t("import.rv_type_remove", { n: index + 1 })}
                    className="ims-x"
                    disabled={busy}
                    onClick={() =>
                      setLines((prior) => prior.filter((l) => l.id !== line.id))
                    }
                    type="button"
                  >
                    <Glyph name="bad" />
                  </button>
                )}
              </div>
              <Amount
                disabled={busy}
                label={t("import.rv_shares")}
                onChange={(quantity) => change(line.id, { quantity })}
                value={line.quantity}
              />
              <Priced
                currencies={currenciesFor(line.currency, base)}
                currency={line.currency}
                disabled={busy}
                label={t("import.rv_price_paid")}
                onChange={(price) => change(line.id, { price })}
                onCurrency={(currency) => change(line.id, { currency })}
                value={line.price}
              />
              {line.asksDay && (
                <div className="ims-full">
                  <Day
                    disabled={busy}
                    onChange={(date) => change(line.id, { date })}
                    value={line.date}
                  />
                </div>
              )}
            </li>
          ))}
        </ol>
        {lines.length < MOST && (
          <button
            className="ims-second"
            disabled={busy}
            onClick={() =>
              setLines((prior) => [
                ...prior,
                blank(Math.max(...prior.map((l) => l.id)) + 1),
              ])
            }
            type="button"
          >
            {t("import.rv_type_more")}
          </button>
        )}
        <p className="ims-problem" role="alert">
          {problem}
        </p>
        {busy && <Status label={t("import.rv_type_saving")} />}
        <button className="ims-go" disabled={busy || ready === 0} type="submit">
          {ready === 0
            ? t("import.rv_type_none")
            : vocab.tn("import.rv_type_save", ready)}
        </button>
        <p className="ims-note">{t("import.rv_type_note")}</p>
      </form>
    </Step>
  );
}

/** The latest day the line's price was paid on the market, or the line as it
 *  was: a price in another currency than the listing's says nothing. */
async function day(line: Line): Promise<Line> {
  if (line.date) return line;
  const price = priceOf(line.price);
  if (price === null) return line;
  try {
    const found = await buyDates(
      {
        row: line.id,
        ticker: line.ticker,
        isin: "",
        quantity: 0,
        currency: line.currency,
        cost: price,
      },
      price,
    );
    const run = found.runs[0];
    if (!run || found.currency.toUpperCase() !== line.currency) return line;
    return { ...line, date: run.day, ticker: found.symbol || line.ticker };
  } catch {
    return line;
  }
}
