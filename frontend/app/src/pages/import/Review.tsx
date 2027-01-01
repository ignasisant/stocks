/**
 * The review: what the statement says, one question per screen.
 *
 * It used to be one page of tiers, all of it true and none of it an answer to
 * "what do I do now". So the reader is asked what only they can say, a screen
 * a question (`doubtsOf`), and is then shown their companies, not their rows,
 * and asked the one thing they can judge at a glance: is this your portfolio?
 * "Something is off" is a button beside "Yes, save", and leads to the company,
 * the operation and the field that is wrong.
 *
 * Nothing is hidden by being out of the way. The duplicates, what the parser
 * left out and every single row are under the companies, folded, because a bad
 * export must not be able to corrupt a cost basis in silence.
 *
 * Nothing here is written until "Yes, save". A correction goes to the server to
 * be checked (`recheck`) and comes back as the same kind of preview.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { calendarDay } from "../../shell/dates";
import { useT } from "../../shell/i18n";
import { reportProblem } from "../../shell/report";
import { useAccount } from "../../shell/session";
import { Status } from "../../ui/Status";
import { answerTicker, note, recheck, written } from "./api";
import type {
  Ask,
  Meaning,
  Outcome,
  Platform,
  Preview,
  Result,
  Row,
  Staged,
} from "./api";
import { BrokerField } from "./Broker";
import { Refused, useWrite } from "./Commit";
import { CompanyName, Mark, useCompany } from "./Company";
import { Edit } from "./Edit";
import { corrected, inDoubt } from "./fixes";
import type { Fix } from "./fixes";
import { Glyph } from "./Glyph";
import { keepReview, reviewOf } from "./kept";
import { tradedAs } from "./lines";
import { Money } from "./Money";
import { names } from "./repairs";
import {
  coinOf,
  confirmed,
  costless,
  doubtsOf,
  dropped,
  formerTickers,
  merged,
  misread,
  opened,
  positionsOf,
  repriced,
  reread as readAgain,
  rowKey,
  rowsOf,
  spanOf,
  without,
} from "./doubts";
import type { Doubt, Position, Review as State } from "./doubts";
import { SkippedGroups } from "./Skipped";
import { Choice, Choices, Step } from "./Step";
import { RowTable } from "./Tables";
import { moneyOf } from "./tally";
import { useVocabulary } from "./text";
import { Doubted, Rename } from "./Tickers";
import { fileOf } from "./ToAssistant";
import type { Draft } from "./typed";
import { Unlisted } from "./Venues";
import type { WipeChoice } from "./Wipe";

/** Where the reader is. "next" is the first question left, or the check. */
type At =
  | { on: "next" }
  | { on: "wrong" }
  | { on: "pick" }
  | { on: "position"; ticker: string }
  | { on: "edit"; row: Row | null; draft?: Partial<Draft>; back: At }
  | { on: "discard"; back: At };

const NEXT: At = { on: "next" };

export function Review({
  preview: read,
  reading,
  reread,
  platforms,
  staged,
  wipe,
  held,
  readAs,
  extra,
  onDiscard,
  onCommitted,
}: {
  preview: Preview;
  /** What this review is of, for the way back to it (`kept`). */
  reading: string;
  /** The same file read again, with what the reader said its words mean. */
  reread: (
    said: Record<string, Meaning>,
    recipe: Preview["recipe"],
  ) => Promise<Outcome<Preview>>;
  platforms: Platform[];
  staged: Staged;
  wipe: WipeChoice;
  /** Companies held now; null until read. */
  held: ReadonlySet<string> | null;
  /** Who read the file, and the way to say it was somebody else's. */
  readAs: ReactNode;
  /** What else the page offers under the companies (the wipe). */
  extra?: ReactNode;
  /** Back to choosing a file. */
  onDiscard: () => void;
  onCommitted: (result: Result, sent: Row[], shown: Preview) => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const me = useAccount();
  const [left] = useState(() => reviewOf(reading, read));
  const [state, setState] = useState<State>(() => left?.state ?? opened(read));
  const doubts = useMemo(() => doubtsOf(state), [state]);
  // How many there were, so "2 of 3" counts up while the list runs down.
  const [total, setTotal] = useState(left?.total ?? doubts.length);
  useEffect(() => setTotal((n) => Math.max(n, doubts.length)), [doubts.length]);
  useEffect(
    () => keepReview(reading, read, state, total),
    [reading, read, state, total],
  );
  const [at, setAt] = useState<At>(NEXT);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const { batch } = state;
  const saving = useWrite(staged, wipe, (result, sent) =>
    onCommitted(result, sent, batch),
  );

  const go = (to: At) => {
    setProblem(null);
    setAt(to);
  };
  const settle = (next: State) => {
    setState(next);
    go(NEXT);
  };

  /** `rows` instead of the lot's: read again, and the review carries on. */
  const change = async (rows: Row[], next: State = state) => {
    if (rows.length === 0) {
      settle({ ...next, batch: { ...next.batch, importable: [], rejected: [] } });
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const outcome = await recheck(rows, next.batch, wipe.on);
      if (outcome.ok) settle({ ...next, batch: merged(next.batch, outcome.value) });
      else setProblem(t("import.rv_recheck_failed"));
    } catch {
      setProblem(t("import.rv_recheck_failed"));
    } finally {
      setBusy(false);
    }
  };

  /** A word of the statement explained: the file is read again with it. */
  const tell = async (ask: Ask, meaning: Meaning) => {
    note("doubt", `word:${meaning}`, batch.digest);
    const said = { ...state.said, [ask.word]: meaning };
    setBusy(true);
    setProblem(null);
    try {
      const outcome = await reread(said, batch.recipe);
      if (outcome.ok) settle(readAgain(state, outcome.value, said));
      else setProblem(t("import.rv_recheck_failed"));
    } catch {
      setProblem(t("import.rv_recheck_failed"));
    } finally {
      setBusy(false);
    }
  };

  const leave = (rows: Row[]) => {
    note("doubt", "left_out", batch.digest);
    // A refused row held nothing up; one that was going in may have.
    const refused = new Set(batch.rejected.map(rowKey));
    if (rows.every((row) => refused.has(rowKey(row)))) settle(dropped(state, rows));
    else
      void change(rows.reduce(without, rowsOf(batch)), {
        // What it cost was never in the file: leaving it out faults no reading.
        ...(rows.every(costless) ? state : misread(state)),
        out: [...state.out, ...rows],
      });
  };
  const recover = (row: Row) =>
    void change([...rowsOf(batch), row], { ...state, out: without(state.out, row) });
  const rename = (fix: Fix) => {
    const next = { ...state, batch: corrected(batch, fix), placed: false };
    // Said right as it is: nothing moved, so nothing is asked again.
    if (fix.symbol === fix.code) settle(next);
    else {
      note("edited", "company", batch.digest);
      void change(rowsOf(next.batch), next);
    }
  };
  const save = (row: Row, from: Row | null) => {
    note("edited", from ? "row" : "new", batch.digest);
    const rest = from ? without(rowsOf(batch), from) : rowsOf(batch);
    // One added is one the file never had; one changed is one it was misread in.
    void change([...rest, row], from && !costless(from) ? misread(state) : state);
  };

  const discard = () => go({ on: "discard", back: at });
  const edit = (row: Row) => go({ on: "edit", row, back: at });

  if (at.on === "discard")
    return (
      <Step
        key="discard"
        lede={t("import.rv_discard_note")}
        title={t("import.rv_discard_ask")}
      >
        <div className="ims-foot-still">
          <button className="ims-go" onClick={() => go(at.back)} type="button">
            {t("import.rv_discard_no")}
          </button>
          <button
            className="ims-second"
            onClick={() => {
              note("discarded", "", batch.digest);
              onDiscard();
            }}
            type="button"
          >
            {t("import.rv_discard")}
          </button>
        </div>
      </Step>
    );

  if (at.on === "edit") {
    const { row } = at;
    return (
      <Edit
        busy={busy}
        draft={at.draft}
        key="edit"
        onBack={() => go(at.back)}
        onDrop={row ? () => leave([row]) : undefined}
        onSave={(next) => save(next, row)}
        problem={problem}
        row={row}
      />
    );
  }

  const doubt = doubts[0];
  if (at.on === "next" && doubt) {
    const n = Math.max(1, total - doubts.length + 1);
    return (
      <Question
        busy={busy}
        doubt={doubt}
        // A new question is a new screen: the focus and the top of the page.
        key={`${n}:${keyOf(doubt)}`}
        label={t("import.rv_doubt_n", {
          n: vocab.num(n, 0),
          total: vocab.num(Math.max(total, doubts.length), 0),
        })}
        onAnswer={{ change, edit, leave, rename, settle, tell, go }}
        onDiscard={discard}
        platforms={platforms}
        problem={problem}
        doubts={doubts}
        state={state}
      />
    );
  }

  if (at.on === "wrong")
    return (
      <Step
        key="wrong"
        label={t("import.rv_wrong_label")}
        onBack={() => go(NEXT)}
        onDiscard={discard}
        title={t("import.rv_wrong_q")}
      >
        <Choices>
          <Choice
            onClick={() => go({ on: "pick" })}
            sub={t("import.rv_wrong_value_sub")}
            title={t("import.rv_wrong_value")}
          />
          <Choice
            onClick={() => go({ on: "edit", row: null, back: at })}
            sub={t("import.rv_wrong_missing_sub")}
            title={t("import.rv_wrong_missing")}
          />
          <Choice
            onClick={() => {
              note("replace", "", batch.digest);
              onDiscard();
            }}
            sub={t("import.rv_wrong_file_sub")}
            title={t("import.rv_wrong_file")}
          />
          <Choice
            onClick={() => {
              note("wrong", "report", batch.digest);
              reportProblem("bug", {
                page: "import",
                file: { name: staged.filename, blob: fileOf(staged) },
              });
            }}
            sub={t("import.rv_wrong_all_sub")}
            title={t("import.rv_wrong_all")}
          />
        </Choices>
      </Step>
    );

  const going = written(batch, state.keep);
  const positions = positionsOf(going, held ?? undefined);
  const company = (position: Position) => (
    <Choice
      key={position.ticker}
      lead={<Mark ticker={position.ticker} />}
      onClick={() => go({ on: "position", ticker: position.ticker })}
      sub={
        position.held === null
          ? vocab.tn("import.rv_ops", position.rows.length)
          : position.held === 0
            ? position.rows.some((row) => row.action === "sell")
              ? t("import.rv_sold_all")
              : vocab.tn("import.rv_ops", position.rows.length)
            : [
                coinOf(position.ticker)
                  ? `${vocab.shares(position.held)} ${coinOf(position.ticker)}`
                  : position.held === 1
                    ? t("import.rv_held_one")
                    : t("import.rv_held", { n: vocab.shares(position.held) }),
                position.average === null
                  ? ""
                  : t("import.rv_average", {
                      price: vocab.price(position.average, position.currency),
                    }),
              ]
                .filter(Boolean)
                .join(" · ")
      }
      title={<CompanyName ticker={position.ticker} />}
    />
  );

  if (at.on === "pick")
    return (
      <Step
        key="pick"
        label={t("import.rv_step_fix")}
        onBack={() => go({ on: "wrong" })}
        onDiscard={discard}
        title={t("import.rv_pick_title")}
      >
        <Choices>{positions.map(company)}</Choices>
      </Step>
    );

  if (at.on === "position") {
    const position = positions.find((p) => p.ticker === at.ticker);
    if (position)
      return (
        <One
          busy={busy}
          key={`position:${position.ticker}`}
          onBack={() => go(NEXT)}
          onDiscard={discard}
          onEdit={edit}
          onLeave={() => leave(position.rows)}
          onRename={rename}
          position={position}
          problem={problem}
        />
      );
  }

  // ---------------------------------------------------------------- the check
  const dupes = batch.importable.filter((row) => row.duplicate);
  const renamed = formerTickers(batch.importable);
  const span = spanOf(going);
  const money = batch.base ? moneyOf(going) : null;
  const manual = batch.skipped.filter((row) => row.manual === true).length;
  const replaced = batch.replaces ?? [];
  // The broker the reader named says more than "generic CSV" does.
  const named =
    platforms.find((p) => p.key === state.broker)?.label ||
    (state.broker === "other" ? "" : state.broker);
  const from = batch.platform === "generic" ? named || "" : batch.label || named || "";
  const missing =
    going.length === 0
      ? t(dupes.length > 0 ? "import.all_duplicates" : "import.no_importable")
      : wipe.on && !names(wipe.confirm, me.email ?? "")
        ? t("import.commit_needs_email")
        : null;
  return (
    <Step
      key="check"
      label={t("import.rv_check_label")}
      lede={
        span
          ? vocab.tn(
              from ? "import.rv_check_from" : "import.rv_check_lede",
              going.length,
              {
                platform: from,
                from: calendarDay(span.from),
                to: calendarDay(span.to),
              },
            )
          : undefined
      }
      onDiscard={discard}
      title={t(going.length > 0 ? "import.rv_check_q" : "import.rv_check_none")}
    >
      {staged.example && <p className="ims-note">{t("portfolio.demo_banner")}</p>}
      {batch.unavailable && <p className="ims-note">{t("import.read_model_off")}</p>}
      {money && batch.base && <Money base={batch.base} figures={money} />}
      {batch.settled && <p className="ims-note">{t("import.rv_settled")}</p>}
      {!!batch.earlier?.length && (
        <p className="im-line-warn">
          {t("import.rv_earlier", { names: batch.earlier.join(", ") })}
        </p>
      )}
      {batch.settled === false && (
        <p className="im-line-warn">
          {t("import.rv_unsettled", { names: (batch.unsettled ?? []).join(", ") })}
        </p>
      )}
      {positions.length > 0 && (
        <Choices label={t("import.rv_companies")}>{positions.map(company)}</Choices>
      )}
      {replaced.length > 0 && (
        <p className="ims-note">
          {vocab.tn("import.rv_replaces", replaced.length, {
            names: replaced.join(", "),
          })}
        </p>
      )}
      {state.out.length > 0 && (
        <ul className="ims-outs">
          {state.out.map((row, index) => (
            <li key={`${rowKey(row)}:${index}`}>
              <span>
                {t("import.rv_out", {
                  what: `${row.ticker}, ${lowered(vocab.said(row))}`,
                })}
              </span>
              <button
                className="ims-link"
                disabled={busy}
                onClick={() => recover(row)}
                type="button"
              >
                {t("import.rv_recover")}
              </button>
            </li>
          ))}
        </ul>
      )}
      {busy && <Status label={t("import.rv_checking")} />}
      {problem && (
        <p className="ims-problem" role="alert">
          {problem}
        </p>
      )}

      {missing && <p className="im-line-warn">{missing}</p>}
      {saving.refusal && <Refused refusal={saving.refusal} staged={staged} />}
      {going.length === 0 ? (
        <div className="ims-foot-still">
          <button className="ims-go" onClick={onDiscard} type="button">
            {t("import.import_another")}
          </button>
        </div>
      ) : (
        <>
          <div className="ims-foot">
            <button
              className="ims-go"
              disabled={missing !== null || busy || saving.busy}
              onClick={() => void saving.write(batch, state.broker, state.keep)}
              type="button"
            >
              {t(saving.busy ? "import.rv_saving" : "import.rv_yes")}
            </button>
            <button
              className="ims-second"
              disabled={saving.busy}
              onClick={() => {
                note("wrong", "", batch.digest);
                go({ on: "wrong" });
              }}
              type="button"
            >
              {t("import.rv_no")}
            </button>
          </div>
          {batch.prices_unasked && (
            <p className="ims-note">{t("import.rv_prices_unasked")}</p>
          )}
          <p className="ims-note">{t("import.rv_nothing_yet")}</p>
        </>
      )}

      <div className="ims-more">
        {readAs}
        {renamed.map((company) => (
          <div className="ims-dupes" key={`${company.ticker}:${company.known}`}>
            <p className="im-line-warn">
              {vocab.tn(
                company.needed ? "import.rv_renamed_needed" : "import.rv_renamed",
                company.rows.length,
                { known: company.known, ticker: company.ticker },
              )}
            </p>
            <Under title={vocab.tn("import.rv_all_rows", company.rows.length)}>
              {() => <RowTable brief rows={company.rows} />}
            </Under>
          </div>
        ))}
        {dupes.length > 0 && (
          <div className="ims-dupes">
            {going.length > 0 && (
              <p className="ims-note">{vocab.tn("import.rv_dupes", dupes.length)}</p>
            )}
            <label className="im-check">
              <input
                checked={state.keep}
                onChange={(event) => setState({ ...state, keep: event.target.checked })}
                type="checkbox"
              />
              {t("import.duplicates_keep")}
            </label>
          </div>
        )}
        {going.length > 0 && (
          <Under title={vocab.tn("import.rv_all_rows", going.length)}>
            {() => <RowTable issues="warnings" rows={going} tall />}
          </Under>
        )}
        {batch.skipped.length > 0 && (
          <Under
            open={manual > 0 || going.length === 0}
            title={
              manual > 0
                ? vocab.tn("import.skipped_manual", manual)
                : vocab.tn("import.rv_not_ops", batch.skipped.length)
            }
          >
            {() => <SkippedGroups rows={batch.skipped} />}
          </Under>
        )}
        {extra}
      </div>
    </Step>
  );
}

/** Something true that asks for nothing: closed, and drawn when opened. */
function Under({
  title,
  open: start = false,
  children,
}: {
  title: string;
  open?: boolean;
  children: () => ReactNode;
}) {
  const [open, setOpen] = useState(start);
  return (
    <details
      className="ims-under"
      onToggle={(event) => setOpen(event.currentTarget.open)}
      open={open}
    >
      <summary>
        <span>{title}</span>
        <Glyph name="down" />
      </summary>
      {open && <div className="ims-under-body">{children()}</div>}
    </details>
  );
}

/** What tells one question from the next, for the screen to start over. */
function keyOf(doubt: Doubt): string {
  if (doubt.kind === "word") return `word:${doubt.ask.word}`;
  if (doubt.kind === "sold") return `sold:${doubt.ticker}`;
  if (doubt.kind === "price" || doubt.kind === "cost" || doubt.kind === "refused")
    return `${doubt.kind}:${rowKey(doubt.row)}`;
  return doubt.kind;
}

type Answers = {
  change: (rows: Row[], next?: State) => Promise<void>;
  edit: (row: Row) => void;
  leave: (rows: Row[]) => void;
  rename: (fix: Fix) => void;
  settle: (next: State) => void;
  tell: (ask: Ask, meaning: Meaning) => Promise<void>;
  go: (to: At) => void;
};

/** One doubt, as a question with its answers. */
function Question({
  doubt,
  doubts,
  state,
  label,
  platforms,
  busy,
  problem,
  onAnswer,
  onDiscard,
}: {
  doubt: Doubt;
  doubts: Doubt[];
  state: State;
  label: string;
  platforms: Platform[];
  busy: boolean;
  problem: string | null;
  onAnswer: Answers;
  onDiscard: () => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const { batch } = state;
  const about =
    doubt.kind === "sold"
      ? doubt.ticker
      : doubt.kind === "price" || doubt.kind === "cost" || doubt.kind === "refused"
        ? doubt.row.ticker
        : "";
  const company = useCompany(about);
  const [origin, setOrigin] = useState("");
  // Said once per question, so a kind nobody can answer shows in the logs.
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current) return;
    asked.current = true;
    note("doubt", doubt.kind, batch.digest);
  }, [doubt.kind, batch.digest]);

  const frame = (title: string, lede: ReactNode, body: ReactNode) => (
    <Step label={label} lede={lede} onDiscard={onDiscard} title={title}>
      <div className="ims-body" inert={busy}>
        {body}
      </div>
      {busy && <Status label={t("import.rv_checking")} />}
      {problem && (
        <p className="ims-problem" role="alert">
          {problem}
        </p>
      )}
    </Step>
  );

  if (doubt.kind === "word") {
    const { ask } = doubt;
    return frame(
      t("import.rv_word_q", { word: ask.word }),
      vocab.tn(ask.date ? "import.rv_word_lede" : "import.rv_word_undated", ask.rows, {
        what: `${vocab.shares(ask.quantity)} ${ask.asset}`,
        date: ask.date ? calendarDay(ask.date) : "",
      }),
      <Choices>
        {ask.options.map((meaning) => (
          <Choice
            key={meaning}
            onClick={() => void onAnswer.tell(ask, meaning)}
            sub={t(`import.rv_word_${meaning}_sub`)}
            title={t(`import.rv_word_${meaning}`)}
          />
        ))}
        <Choice
          onClick={() => {
            note("doubt", "word:unsure", batch.digest);
            onAnswer.settle({ ...state, unknown: [...state.unknown, ask.word] });
          }}
          sub={t("import.rv_word_unsure_sub")}
          title={t("import.rv_unsure")}
        />
      </Choices>,
    );
  }

  if (doubt.kind === "tickers") {
    const askable = doubt.codes.filter((code) =>
      tradedAs(batch.importable.filter(inDoubt), code),
    );
    return frame(
      t(doubt.codes.length === 1 ? "import.rv_names_q_one" : "import.rv_names_q"),
      t("import.rv_names_lede"),
      <>
        <Doubted
          codes={doubt.codes}
          onAnswer={onAnswer.rename}
          rows={batch.importable}
        />
        {(doubt.codes.length > 1 || askable.length === 0) && (
          <button
            className="ims-quiet"
            onClick={() => {
              for (const code of askable) {
                const traded = tradedAs(batch.importable, code)!;
                void answerTicker(
                  code,
                  traded.currency,
                  traded.fills,
                  "",
                  "doubt",
                ).catch(() => undefined);
              }
              const right = batch.importable.filter(inDoubt).reduce(
                (kept, row) =>
                  corrected(kept, {
                    code: row.ticker,
                    currency: row.currency,
                    symbol: row.ticker,
                  }),
                batch,
              );
              onAnswer.settle({ ...state, batch: { ...right, doubted: [] } });
            }}
            type="button"
          >
            {t("import.rv_names_ok")}
          </button>
        )}
      </>,
    );
  }

  if (doubt.kind === "sold") {
    const { rows, selling, held } = doubt;
    const first = rows[0]!;
    const others = doubts.filter((d) => d.kind === "sold");
    return frame(
      t("import.rv_sold_q", { company }),
      vocab.tn("import.rv_sold_lede", rows.length, {
        selling: vocab.shares(selling),
        held: vocab.shares(held),
      }),
      <>
        {rows.length === 1 && <Said row={first} />}
        <Choices>
          <Choice
            onClick={() =>
              onAnswer.go({
                on: "edit",
                row: null,
                draft: {
                  ticker: doubt.ticker,
                  action: "buy",
                  quantity: String(Number(Math.max(0, selling - held).toFixed(6))),
                  currency: first.currency,
                },
                back: NEXT,
              })
            }
            sub={t("import.rv_sold_add_sub", { n: vocab.shares(selling - held) })}
            title={t("import.rv_sold_add")}
          />
          {rows.length === 1 && (
            <Choice
              onClick={() => onAnswer.edit(first)}
              sub={t("import.rv_sold_fix_sub")}
              title={t("import.rv_sold_fix")}
            />
          )}
          <Choice
            onClick={() => onAnswer.leave(rows)}
            sub={vocab.tn("import.rv_sold_leave_sub", rows.length)}
            title={t("import.rv_unsure")}
          />
        </Choices>
        {others.length > 1 && (
          <button
            className="ims-quiet"
            onClick={() =>
              onAnswer.leave(others.flatMap((d) => (d.kind === "sold" ? d.rows : [])))
            }
            type="button"
          >
            {t("import.rv_sold_leave_all", { n: vocab.num(others.length, 0) })}
          </button>
        )}
      </>,
    );
  }

  if (doubt.kind === "cost") {
    const { row, others } = doubt;
    return frame(
      t("import.rv_cost_q", { company }),
      t("import.rv_cost_lede"),
      <>
        <Said row={row} />
        <Choices>
          <Choice
            onClick={() => onAnswer.edit(row)}
            sub={t("import.rv_cost_add_sub")}
            title={t("import.rv_cost_add")}
          />
          <Choice
            onClick={() => onAnswer.leave([row])}
            sub={t("import.rv_refused_leave_sub")}
            title={t("import.rv_unsure")}
          />
        </Choices>
        {others.length > 1 && (
          <button
            className="ims-quiet"
            onClick={() => onAnswer.leave(others)}
            type="button"
          >
            {t("import.rv_cost_leave_all", { n: vocab.num(others.length, 0) })}
          </button>
        )}
      </>,
    );
  }

  if (doubt.kind === "price") {
    const { row, close, fixed } = doubt;
    const said = vocab.price(row.price, row.currency);
    return frame(
      t("import.rv_price_q", { company, price: said }),
      t(fixed === null ? "import.rv_price_lede" : "import.rv_price_comma", {
        close: vocab.price(close, row.currency),
      }),
      <>
        <Said row={row} />
        {fixed !== null && (
          <button
            className="ims-go"
            onClick={() => {
              note("edited", "comma", batch.digest);
              onAnswer.settle(repriced(state, row, fixed));
            }}
            type="button"
          >
            {t("import.rv_price_fixed", { price: vocab.price(fixed, row.currency) })}
          </button>
        )}
        <Choices>
          <Choice
            onClick={() => onAnswer.edit(row)}
            sub={t("import.rv_price_other_sub")}
            title={t("import.rv_price_other")}
          />
          <Choice
            onClick={() => onAnswer.settle(confirmed(state, row))}
            sub={t("import.rv_price_right_sub", { price: said })}
            title={t("import.rv_price_right")}
          />
        </Choices>
      </>,
    );
  }

  if (doubt.kind === "refused") {
    const { row } = doubt;
    return frame(
      t("import.rv_refused_q"),
      vocab.issues(row.issues.filter((issue) => issue.severity === "error")),
      <>
        <Said row={row} />
        <Choices>
          <Choice
            onClick={() => onAnswer.edit(row)}
            sub={t("import.rv_refused_fix_sub")}
            title={t("import.rv_refused_fix")}
          />
          <Choice
            onClick={() => onAnswer.leave([row])}
            sub={t("import.rv_refused_leave_sub")}
            title={t("import.rv_unsure")}
          />
        </Choices>
      </>,
    );
  }

  if (doubt.kind === "refusals")
    return frame(
      t("import.rv_refusals_q", { n: vocab.num(doubt.rows.length, 0) }),
      t("import.rv_refusals_lede"),
      <>
        <RowTable brief issues="errors" link={false} rows={doubt.rows} tone="bad" />
        <button
          className="ims-go"
          onClick={() => onAnswer.leave(doubt.rows)}
          type="button"
        >
          {t("import.rv_refusals_leave")}
        </button>
      </>,
    );

  if (doubt.kind === "unlisted")
    return frame(
      vocab.tn("import.rv_unlisted_q", doubt.codes.length, { code: doubt.codes[0]! }),
      t("import.rv_unlisted_lede"),
      <Unlisted
        codes={doubt.codes}
        onDone={(placed) => {
          const next = { ...state, placed: true };
          // The rows are read again under their new prices.
          if (placed) void onAnswer.change(rowsOf(batch), next);
          else onAnswer.settle(next);
        }}
        rows={batch.importable}
      />,
    );

  return frame(
    t("import.rv_broker_q"),
    null,
    <>
      <BrokerField asked onChange={setOrigin} platforms={platforms} preview={batch} />
      <button
        className="ims-go"
        disabled={origin === ""}
        onClick={() => onAnswer.settle({ ...state, broker: origin })}
        type="button"
      >
        {t("import.rv_go_on")}
      </button>
    </>,
  );
}

/** The operation a question is about, as the statement says it. */
function Said({ row }: { row: Row }) {
  const vocab = useVocabulary();
  return (
    <div className="ims-said">
      <Mark ticker={row.ticker} />
      <span className="ims-row-text">
        <span className="ims-row-title">
          {row.ticker ? <CompanyName ticker={row.ticker} /> : "—"}
        </span>
        <span className="ims-row-sub">{calendarDay(row.date)}</span>
      </span>
      <span className="ims-said-what">{vocab.said(row)}</span>
    </div>
  );
}

/** One company of the lot: its operations, its name, and leaving it out. */
function One({
  position,
  busy,
  problem,
  onBack,
  onDiscard,
  onEdit,
  onRename,
  onLeave,
}: {
  position: Position;
  busy: boolean;
  problem: string | null;
  onBack: () => void;
  onDiscard: () => void;
  onEdit: (row: Row) => void;
  onRename: (fix: Fix) => void;
  onLeave: () => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const company = useCompany(position.ticker);
  const named = tradedAs(position.rows, position.ticker) !== null;
  return (
    <Step
      label={t("import.rv_step_fix")}
      lead={<Mark ticker={position.ticker} />}
      lede={company === position.ticker ? undefined : position.ticker}
      onBack={onBack}
      onDiscard={onDiscard}
      title={company}
    >
      <div className="ims-body" inert={busy}>
        <section aria-labelledby="ims-ops" className="ims-part">
          <h2 className="ims-h2" id="ims-ops">
            {t("import.rv_pick_op")}
          </h2>
          <Choices>
            {position.rows.map((row, index) => (
              <Choice
                key={`${rowKey(row)}:${index}`}
                onClick={() => onEdit(row)}
                sub={calendarDay(row.date)}
                title={vocab.said(row)}
              />
            ))}
          </Choices>
        </section>
        {named && (
          <section aria-labelledby="ims-co" className="ims-part">
            <h2 className="ims-h2" id="ims-co">
              {t("import.rv_not_company")}
            </h2>
            <Rename code={position.ticker} onAnswer={onRename} rows={position.rows} />
          </section>
        )}
        <button className="ims-quiet" onClick={onLeave} type="button">
          {t("import.rv_leave_company", { company })}
        </button>
      </div>
      {busy && <Status label={t("import.rv_checking")} />}
      {problem && (
        <p className="ims-problem" role="alert">
          {problem}
        </p>
      )}
    </Step>
  );
}

/** "Venta de 20 a 144 US$" inside a sentence: the first letter, not the currency. */
function lowered(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}
