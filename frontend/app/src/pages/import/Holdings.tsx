/**
 * A holdings report, dated line by line before anything is written.
 *
 * The file says what is held and at best the average paid, never when. Each
 * line asks for the price paid (the report's own cost, when it printed one)
 * and offers the days that price was on the board: the stretches of sessions
 * whose low-high range held it (`/import/buy-dates`), newest first. The reader
 * picks one or types a day; a line left undated is left out, never guessed.
 *
 * The days are asked per line, on a press: each answer is a download of the
 * listing's whole history, and a report of thirty lines should not spend thirty
 * of them on arrival. The commit (`children`) is the same panel as a
 * statement's, handed the dated lines as its rows.
 */

import { NumberInput } from "../../ui/NumPad";
import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { ApiError } from "../../shell/api";
import { useT } from "../../shell/i18n";
import { TickerCell } from "../../shell/tickers";
import { useInView } from "../../shell/useInView";
import { useApi } from "../../shell/useApi";
import { Skeleton } from "../../shell/Loading";
import { Status } from "../../ui/Status";
import { buyDates, like } from "./api";
import type { BuyDates, Holding, Preview } from "./api";
import { Eyebrow } from "./Card";
import {
  MIN_DAY,
  boughtAs,
  currencyProblem,
  dayProblem,
  lineOf,
  named,
  priceOf,
  priceProblem,
  today,
  undated,
} from "./dating";
import type { Dating, Problem } from "./dating";
import { Offer } from "./Suggest";
import { useVocabulary } from "./text";

export function Holdings({
  preview,
  children,
}: {
  preview: Preview;
  /** The commit, handed the preview with the dated lines as its rows. */
  children?: (dated: Preview) => ReactNode;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const holdings = useMemo(() => preview.holdings ?? [], [preview.holdings]);
  const [dating, setDating] = useState<Record<number, Dating>>(() =>
    Object.fromEntries(holdings.map((holding) => [holding.row, undated(holding)])),
  );

  const of = (holding: Holding) => dating[holding.row] ?? undated(holding);
  const rows = holdings.flatMap((holding) => {
    const row = boughtAs(holding, of(holding));
    return row ? [row] : [];
  });
  const dated = { ...preview, importable: rows, rejected: [], skipped: [] };

  const change = (holding: Holding, patch: Partial<Dating>) =>
    setDating((prior) => ({
      ...prior,
      [holding.row]: { ...(prior[holding.row] ?? undated(holding)), ...patch },
    }));

  return (
    <section aria-labelledby="im-hold-title" className="im-card im-review">
      <header className="im-review-head">
        <h2 className="im-review-title" id="im-hold-title">
          <Eyebrow n={2}>{t("import.hold_title")}</Eyebrow>
          <span className="im-review-sum">
            {vocab.tn("import.hold_sum", rows.length, {
              total: vocab.num(holdings.length, 0),
            })}
          </span>
        </h2>
        <p className="im-fine">{t("import.hold_note")}</p>
      </header>

      {children?.(dated)}

      <ul className="im-holds">
        {holdings.map((holding) => (
          <HoldingLine
            dating={of(holding)}
            holding={holding}
            key={holding.row}
            onChange={(patch) => change(holding, patch)}
          />
        ))}
      </ul>
    </section>
  );
}

type Asked =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "failed"; busy: boolean }
  | { state: "loaded"; answer: BuyDates; price: number };

function HoldingLine({
  holding,
  dating,
  onChange,
}: {
  holding: Holding;
  dating: Dating;
  onChange: (patch: Partial<Dating>) => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const [asked, setAsked] = useState<Asked>({ state: "idle" });
  const price = priceOf(dating.price);
  const id = `im-hold-${holding.row}`;
  // Named in words only, with no code typed yet: nothing to look up.
  const unnamed = named(holding);
  const uncoded = unnamed && !(dating.code ?? "").trim();
  const now = today();
  const wrong = {
    price: priceProblem(dating.price),
    currency: currencyProblem(dating.currency),
    date: dayProblem(dating.date, now),
  };

  const ask = async () => {
    if (price === null) return;
    setAsked({ state: "loading" });
    try {
      const answer = await buyDates(lineOf(holding, dating), price);
      setAsked({ state: "loaded", answer, price });
      // The bars' line is what prices the buy; their currency is the price's
      // when the report never said.
      onChange({
        symbol: answer.symbol,
        currency: dating.currency || answer.currency,
      });
    } catch (error) {
      setAsked({
        state: "failed",
        busy: error instanceof ApiError && error.status === 503,
      });
    }
  };

  const answer = asked.state === "loaded" ? asked.answer : null;

  return (
    <li className="im-hold">
      <div className="im-hold-head">
        {unnamed ? (
          // A name links to no ticker page; it reads as the report printed it.
          <span className="im-tick">{holding.ticker}</span>
        ) : (
          <TickerCell className="im-tick" ticker={dating.symbol || holding.ticker} />
        )}
        {holding.name && (
          // Found from the printed name: the reader checks one against the other.
          <span className="im-fine">
            {t("import.hold_printed", { name: holding.name })}
          </span>
        )}
        <span className="im-fine">
          {vocab.tn("import.hold_shares", holding.quantity, {
            qty: vocab.num(holding.quantity, holding.quantity % 1 ? 4 : 0),
          })}
        </span>
      </div>

      {uncoded && (
        <Likely
          currency={dating.currency}
          name={holding.ticker}
          onPick={(symbol) => onChange({ code: symbol, symbol: undefined })}
        />
      )}

      <div className="im-hold-fields" data-pad-form="">
        {unnamed && (
          <label className="im-hold-field im-hold-coded">
            <span className="im-fine">{t("import.hold_code")}</span>
            <input
              aria-describedby={`${id}-code-note`}
              autoCapitalize="characters"
              autoComplete="off"
              className="im-input im-hold-code"
              onChange={(event) => {
                onChange({ code: event.target.value, symbol: undefined });
                setAsked({ state: "idle" });
              }}
              placeholder="ES0000000000"
              spellCheck={false}
              value={dating.code ?? ""}
            />
            <span className="im-fine" id={`${id}-code-note`}>
              {t("import.hold_code_note")}
            </span>
          </label>
        )}
        <label className="im-hold-field">
          <span className="im-fine">{t("import.hold_price")}</span>
          <span className="im-hold-money">
            <NumberInput
              aria-describedby={`${id}-money-error ${id}-days`}
              aria-invalid={wrong.price !== null}
              className="im-input im-hold-price"
              onChange={(event) => {
                onChange({ price: event.target.value });
                setAsked({ state: "idle" });
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") void ask();
              }}
              value={dating.price}
            />
            <input
              aria-describedby={`${id}-money-error`}
              aria-invalid={wrong.currency !== null}
              aria-label={t("import.hold_currency")}
              autoCapitalize="characters"
              autoComplete="off"
              className="im-input im-hold-ccy"
              maxLength={3}
              onChange={(event) =>
                onChange({ currency: event.target.value.toUpperCase() })
              }
              placeholder="EUR"
              spellCheck={false}
              value={dating.currency}
            />
          </span>
          <FieldError
            id={`${id}-money-error`}
            problem={wrong.price ?? wrong.currency}
          />
        </label>
        <button
          className="im-btn im-btn-outline"
          data-pad-submit=""
          disabled={
            price === null ||
            uncoded ||
            wrong.currency !== null ||
            asked.state === "loading"
          }
          onClick={() => void ask()}
          type="button"
        >
          {t("import.hold_find")}
        </button>
        <label className="im-hold-field">
          <span className="im-fine">{t("import.hold_date")}</span>
          <input
            aria-describedby={`${id}-date-error`}
            aria-invalid={wrong.date !== null}
            className="im-input im-hold-date"
            max={now}
            min={MIN_DAY}
            onChange={(event) => onChange({ date: event.target.value })}
            type="date"
            value={dating.date}
          />
          <FieldError id={`${id}-date-error`} problem={wrong.date} />
        </label>
      </div>

      <div aria-live="polite" className="im-hold-days" id={`${id}-days`}>
        {asked.state === "loading" && <Status label={t("import.hold_finding")} />}
        {asked.state === "failed" && (
          <p className="im-bad">
            {t(asked.busy ? "import.venue_retry" : "common.failed")}
          </p>
        )}
        {answer && asked.state === "loaded" && answer.runs.length === 0 && (
          <p className="im-fine">
            {t("import.hold_none", {
              price: vocab.num(asked.price, 2),
              currency: answer.currency,
              first: answer.first,
            })}
          </p>
        )}
        {answer && asked.state === "loaded" && answer.runs.length > 0 && (
          <>
            <p className="im-fine">
              {t("import.hold_days", {
                price: vocab.num(asked.price, 2),
                currency: answer.currency,
              })}
            </p>
            <div className="im-chips">
              {answer.runs.map((run) => (
                <button
                  aria-pressed={dating.date === run.day}
                  className={`im-chip${dating.date === run.day ? " im-chip-on" : ""}`}
                  key={run.start}
                  onClick={() => onChange({ date: run.day })}
                  title={
                    run.sessions > 1
                      ? t("import.hold_run", {
                          start: run.start,
                          end: run.end,
                          n: vocab.num(run.sessions, 0),
                        })
                      : undefined
                  }
                  type="button"
                >
                  <span className="im-mono">{run.day}</span>
                </button>
              ))}
            </div>
          </>
        )}
      </div>
    </li>
  );
}

/** The companies and funds a printed name could be, looked up once the line is
 *  on screen: a report can carry dozens. Nothing is drawn when none is like it. */
function Likely({
  name,
  currency,
  onPick,
}: {
  name: string;
  currency: string;
  onPick: (symbol: string) => void;
}) {
  const t = useT();
  const [ref, seen] = useInView<HTMLDivElement>();
  const found = useApi(
    async () => (seen ? ((await like(name, currency)).options ?? []) : null),
    [seen, name],
  );
  const options = found.state === "loaded" ? found.data : null;
  return (
    <div className="im-hold-likely" ref={ref}>
      {found.state === "loading" && (
        <div className="ims-rows">
          <Skeleton shape="list" rows={2} label={t("import.work_suggest")} />
        </div>
      )}
      {options && options.length > 0 && (
        <>
          <p className="im-fine">{t("import.suggest_which")}</p>
          <div className="ims-rows">
            {options.map((option) => (
              <Offer
                key={option.symbol}
                name={option.name}
                onPick={() => onPick(option.symbol)}
                sub={[option.exchange]}
                sure={option.confidence}
                symbol={option.symbol}
              />
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function FieldError({ id, problem }: { id: string; problem: Problem | null }) {
  const t = useT();
  return (
    <span aria-live="polite" className="im-hold-error" id={id}>
      {problem ? t(problem, { min: MIN_DAY }) : null}
    </span>
  );
}
