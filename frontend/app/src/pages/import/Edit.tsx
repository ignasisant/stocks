/** One operation, corrected or written: the only screen with a form in it. */

import { useState } from "react";
import type { FormEvent } from "react";
import { useT } from "../../shell/i18n";
import { useCurrency } from "../../shell/session";
import type { Row } from "./api";
import { MIN_DAY } from "./dating";
import { Company, Mark, useCompany } from "./Company";
import { Amount, Day, Field, Priced } from "./Fields";
import { Step } from "./Step";
import { useVocabulary } from "./text";
import {
  currenciesFor,
  currencyOf,
  draftOf,
  draftProblem,
  isPayment,
  rowOf,
} from "./typed";
import type { Draft } from "./typed";

const ACTIONS = ["buy", "sell", "dividend"];

export function Edit({
  row,
  draft: start,
  busy,
  problem,
  onBack,
  onSave,
  onDrop,
}: {
  /** The operation being corrected; null for a new one. */
  row: Row | null;
  /** What a new one starts with. */
  draft?: Partial<Draft>;
  busy: boolean;
  /** Why the last save did not go through. */
  problem: string | null;
  onBack: () => void;
  onSave: (row: Row) => void;
  /** Leave this operation out. */
  onDrop?: () => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const base = useCurrency();
  // A company the statement only named ("TELEFONICA SA") is no listing: the
  // name is searched for, and the reader picks.
  const [printed] = useState(() => (row && /\s/.test(row.ticker) ? row.ticker : ""));
  const [draft, setDraft] = useState<Draft>(() =>
    row
      ? { ...draftOf(row, vocab.mark), ...(printed ? { ticker: "" } : {}) }
      : {
          ticker: "",
          action: "buy",
          date: "",
          quantity: "",
          price: "",
          currency: base,
          ...start,
        },
  );
  const [missing, setMissing] = useState<string | null>(null);
  const change = (patch: Partial<Draft>) => {
    setMissing(null);
    setDraft((prior) => ({ ...prior, ...patch }));
  };
  const name = useCompany(draft.ticker);
  const payment = isPayment(draft.action);
  // A verb the form does not offer (a split) stays the row's own.
  const actions = ACTIONS.includes(draft.action) ? ACTIONS : [draft.action, ...ACTIONS];

  const save = (event: FormEvent) => {
    event.preventDefault();
    const wrong = draftProblem(draft);
    setMissing(wrong);
    if (!wrong) onSave(rowOf(draft, row));
  };

  return (
    <Step
      label={t(row ? "import.rv_step_fix" : "import.rv_step_new")}
      lead={draft.ticker ? <Mark ticker={draft.ticker} /> : null}
      onBack={onBack}
      title={draft.ticker ? name : t("import.rv_new_title")}
    >
      <form className="ims-form" noValidate onSubmit={save}>
        <div className="ims-full">
          <Company
            disabled={busy}
            hint={printed}
            onChange={(ticker) =>
              change({
                ticker,
                ...(ticker && !row ? { currency: currencyOf(ticker, base) } : {}),
              })
            }
            value={draft.ticker}
          />
        </div>
        <Field label={t("import.rv_action")}>
          <select
            className="ims-input"
            disabled={busy}
            onChange={(event) => change({ action: event.target.value })}
            value={draft.action}
          >
            {actions.map((action) => (
              <option key={action} value={action}>
                {capital(vocab.action(action))}
              </option>
            ))}
          </select>
        </Field>
        <Day disabled={busy} onChange={(date) => change({ date })} value={draft.date} />
        {!payment && (
          <Amount
            disabled={busy}
            label={t(draft.action === "split" ? "import.rv_ratio" : "import.rv_shares")}
            onChange={(quantity) => change({ quantity })}
            value={draft.quantity}
          />
        )}
        <Priced
          currencies={currenciesFor(draft.currency, base)}
          currency={draft.currency}
          disabled={busy}
          label={t(payment ? "import.rv_paid_out" : "import.rv_price")}
          onChange={(price) => change({ price })}
          onCurrency={(currency) => change({ currency })}
          value={draft.price}
        />
        <p className="ims-problem ims-full" role="alert">
          {missing ? t(missing, { min: MIN_DAY }) : problem}
        </p>
        <button className="ims-go ims-full" disabled={busy} type="submit">
          {t(busy ? "import.rv_checking" : row ? "import.rv_save" : "import.rv_add")}
        </button>
      </form>
      {onDrop && (
        <button className="ims-quiet" disabled={busy} onClick={onDrop} type="button">
          {t("import.rv_drop_row")}
        </button>
      )}
    </Step>
  );
}

const capital = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);
