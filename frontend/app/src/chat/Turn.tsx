/**
 * One turn, drawn the way it will be drawn again on the next reload.
 *
 * Reading order is prose first, then provenance, then process — an answer
 * once grew five rows of chrome all weighted like captions, and this is that
 * collapsed. Above the bubble: which lens produced it.
 * Below it: how many pages it stands on, and when it was written.
 *
 * The clock and the elapsed cost only appear on a turn this session watched
 * arrive. `/chat/conversations/{id}` stores neither, so a thread read back
 * carries its words, its lens and its sources and nothing about timing — and
 * a turn is drawn with what it has rather than with a zero standing in for
 * what was never recorded.
 *
 * Memory is said on the turn that used it, both ways. A turn that saved or
 * forgot something ("remember that…") carries a "Memory updated" line with
 * its undo, so a memory is never kept behind the reader's back; one that was
 * handed earlier conversations names them above the answer, so "as we
 * discussed" points at something the reader can open.
 *
 * Every finished answer carries its thumbs in its foot: a follow-up is an
 * answer too. A thumbs-down asks why, once, under the foot — the reason is
 * what says how an answer missed — and a thumbs-up offers a line for what was
 * worth keeping. The vote alone is already sent when it is pressed, so
 * closing either question loses nothing.
 */

import { Fragment, useCallback, useEffect, useId, useState } from "react";
import { ApiError } from "../shell/api";
import { NumbersIn, useLang, useT } from "../shell/i18n";
import { prose } from "../shell/privacy";
import { Glyph } from "../ui/Glyph";
import { Markdown } from "./markdown";
import { Status } from "../ui/Status";
import { toast } from "../ui/toast";
import { ToggleChip } from "../ui/Toggle";
import {
  addMemory,
  dropMemory,
  editMemory,
  noteShot,
  rateTurn,
  replaceMemory,
  reportTurn,
} from "./api";
import {
  capMessage,
  clock,
  figuresIn,
  filed,
  providerLabel,
  skillName,
  stamp,
  took,
} from "./format";
import { ActionCard } from "./ActionCard";
import { GuideCard, useVisit } from "./GuideCard";
import { unshortcode, type GuideState, type GuideStep } from "./guide";
import { PageLink } from "./links";
import { pictureNow, pictureOf } from "./shots";
import { ShotView } from "./ShotView";
import { Sources } from "./Sources";
import { Surfaces } from "./Surfaces";
import { Debate } from "./Debate";
import type { A2uiAction } from "./a2ui";
import type {
  Doc,
  Edits,
  Learned,
  LiveStep,
  PlanStep,
  Rating,
  RatingReason,
  Recalled as Earlier,
  ReportOffer,
  SkillInfo,
  Step,
  Turn as Stored,
} from "./types";
import { Badge } from "../ui/Badge";

/** The line that ticks while the answer is being built, naming what it is doing. */
/** Longest wait worth counting down on screen; a longer one is left to Retry. */
const AUTO_MAX = 60;
/** When the countdown last asked again, so a wall that keeps refusing is not
 *  hammered in a loop: one automatic try a minute, the reader's Retry always. */
let lastAuto = 0;
/** Automatic tries in a row, each one a whole turn again: past `AUTO_STREAK`
 *  inside `STREAK_MS` the wall is not a burst, and the reader decides. */
let autoStreak = 0;
const AUTO_STREAK = 3;
const STREAK_MS = 5 * 60_000;

/**
 * The burst wall's refusal, counted down: "try again in 12s" that actually
 * ticks, and asks the question again by itself when it reaches zero. Retry
 * stays on the bubble, for a reader who does not want to wait.
 */
function Countdown({
  error,
  wait,
  onRetry,
}: {
  error: string;
  wait: number;
  onRetry: () => void;
}) {
  const t = useT();
  const [auto] = useState(() => {
    const since = Date.now() - lastAuto;
    return (
      wait > 0 &&
      wait <= AUTO_MAX &&
      since > 60_000 &&
      (since > STREAK_MS || autoStreak < AUTO_STREAK)
    );
  });
  const [left, setLeft] = useState(wait);
  useEffect(() => {
    if (!auto) return;
    const timer = window.setInterval(() => setLeft((n) => n - 1), 1000);
    return () => window.clearInterval(timer);
  }, [auto]);
  useEffect(() => {
    if (!auto || left > 0) return;
    const now = Date.now();
    autoStreak = now - lastAuto > STREAK_MS ? 1 : autoStreak + 1;
    lastAuto = now;
    onRetry();
  }, [auto, left, onRetry]);
  // No try coming: a wall that names one ("I'll try again in…") says when the
  // reader can instead, rather than a number that never moves.
  const later = `${error}_later`;
  if (!auto && t.has(later))
    return <>{t(later, { minutes: Math.max(1, Math.ceil(wait / 60)) })}</>;
  return <>{t(error, { seconds: Math.max(left, 0) })}</>;
}

function Working({ phase }: { phase?: string }) {
  const t = useT();
  // The server names the phase by its key; an unknown one (a newer server)
  // falls back to the generic line rather than printing a raw key. Outside
  // the bubble's live region, so it is heard before the answer is written.
  const key = `chat.work_${phase ?? "thinking"}`;
  return <Status label={t.has(key) ? t(key) : t("chat.work_thinking")} />;
}

/**
 * The tool trace behind a counter: "3 steps · 4.2s", opened on press.
 *
 * Worth reading once, when an answer looks wrong — not on every scroll past a
 * turn — which is why the lines are folded and only the count shows. A turn
 * that ran nothing says so, with its cost, but only while this session knows
 * the cost: a reloaded answer with no steps has nothing honest to claim.
 */
function Trace({ steps, spent }: { steps: Step[]; spent: string }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const uid = useId();
  const listId = `${uid}-steps`;
  if (!steps.length) {
    return spent ? (
      <span className="ag-chat-clock">{t("chat.no_tools", { took: spent })}</span>
    ) : null;
  }
  const label = t(steps.length === 1 ? "chat.steps_one" : "chat.steps_n", {
    n: steps.length,
    took: spent,
  }).replace(/ · $/, "");
  return (
    <>
      <button
        type="button"
        className="ag-chat-meta-btn"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((was) => !was)}
      >
        {label}
      </button>
      <ul className="ag-chat-steps" id={listId} hidden={!open}>
        {steps.map((step, i) => (
          <li key={i}>
            {step.why && <span className="ag-chat-step-why">{step.why}</span>}
            <code>{step.tool}</code>
            {step.arg && <span> {step.arg}</span>}
            {step.out && <span className="ag-chat-step-out"> → {step.out}</span>}
          </li>
        ))}
      </ul>
    </>
  );
}

/**
 * The screenshots pasted with a question, over it.
 *
 * This device's copies (`shots.keepPicture`): the thread stores what was read,
 * never the picture. One sent in this visit is drawn at once; an older one is
 * looked up on the kept shelf and drawn when found. A reading whose picture
 * is not here — another device, a week gone — draws nothing: the badge under
 * the question still says a screenshot came with it. A press opens the
 * picture large enough to check a figure in (`ShotView`).
 */
function Pictures({ readings }: { readings: string[] }) {
  const t = useT();
  const [urls, setUrls] = useState(() => readings.map(pictureNow));
  const [open, setOpen] = useState<string | null>(null);
  const shut = useCallback(() => setOpen(null), []);
  const asked = readings.join("\u0000");
  useEffect(() => {
    let live = true;
    void Promise.all(asked.split("\u0000").map(pictureOf)).then((found) => {
      if (live && found.some(Boolean)) setUrls(found);
    });
    return () => {
      live = false;
    };
  }, [asked]);
  const shown = urls.flatMap((url) => (url ? [url] : []));
  if (!shown.length) return null;
  return (
    <>
      <ul className="ag-chat-pics">
        {shown.map((url, i) => (
          <li key={i}>
            <button
              type="button"
              className="ag-chat-pic"
              aria-label={t("chat.shot_open")}
              onClick={() => {
                setOpen(url);
                noteShot("opened");
              }}
            >
              <img src={url} alt={t("chat.shot_alt")} />
            </button>
          </li>
        ))}
      </ul>
      {open && <ShotView url={open} onClose={shut} />}
    </>
  );
}

/**
 * What a model read in the screenshots pasted with a question.
 *
 * Every answer after the question is written from this text alone, not from
 * the picture. So the text is what there is to check: a price read one digit
 * off here is an answer one digit off. Folded, like the trace, for the same
 * reason: worth reading when an answer looks wrong, not on every scroll past
 * it.
 */
function Shots({ readings }: { readings: string[] }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <button
        type="button"
        className="ag-chat-meta-btn"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((was) => !was)}
      >
        {t(readings.length === 1 ? "chat.shot_badge" : "chat.shot_badge_n", {
          n: readings.length,
        })}
      </button>
      <div className="ag-chat-shotread" id={id} hidden={!open}>
        <p>{t("chat.shot_read_hint")}</p>
        {readings.map((text, i) => (
          <pre className="ag-chat-pre" key={i}>
            {text}
          </pre>
        ))}
      </div>
    </>
  );
}

/**
 * The documents sent with a question, over it: a name each, so the thread
 * shows a file went with the words. What was sent of it is under the
 * question (`Docs`).
 */
function DocNames({ docs }: { docs: Doc[] }) {
  const t = useT();
  return (
    <ul className="ag-chat-docs ag-chat-docs-sent">
      {docs.map((doc, i) => (
        <li className="ag-chat-doc" key={i}>
          <Glyph name="attach" size={13} />
          <span className="ag-chat-doc-name">{doc.name || t("chat.doc_pasted")}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * The text of the documents sent with a question.
 *
 * What the answer was written from — a PDF's words as a program lifted them
 * off the page, tables flattened to lines — and how much of it: a long one
 * went as its beginning, and an answer that says "not in the document" may
 * mean "not in the part that was sent". Folded, as the screenshots' reading
 * is.
 */
function Docs({ docs }: { docs: Doc[] }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <button
        type="button"
        className="ag-chat-meta-btn"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((was) => !was)}
      >
        {t(docs.length === 1 ? "chat.doc_badge" : "chat.doc_badge_n", {
          n: docs.length,
        })}
      </button>
      <div className="ag-chat-shotread" id={id} hidden={!open}>
        <p>{t("chat.doc_read_hint")}</p>
        {docs.map((doc, i) => (
          <Fragment key={i}>
            <p className="ag-chat-doc-head">
              {doc.name || t("chat.doc_pasted")}
              {doc.cut && ` · ${t("chat.doc_cut")}`}
            </p>
            <pre className="ag-chat-pre">{doc.text}</pre>
          </Fragment>
        ))}
      </div>
    </>
  );
}

/**
 * The research under an answer still being written, line by line as it runs.
 *
 * Open, unlike the trace it turns into: while the reader waits, what is being
 * looked up *is* the thing worth reading, and a line that says "search_web ·
 * nvidia guidance …" and then "→ 5 results" is the difference between a
 * spinner and watching someone work. Beside the status line, never instead
 * of it: every wait still names itself.
 *
 * A call the model said the purpose of reads as that sentence ("Noticias de
 * ASML de hoy"), in the reader's words; the tool and its argument are for
 * the folded trace. Laid side by side, a deep gather's first lines are its
 * plan.
 */
function Live({ steps }: { steps: LiveStep[] }) {
  return (
    <ul className="ag-chat-steps ag-chat-live">
      {steps.map((step) => (
        <li key={step.id} aria-busy={step.out === undefined}>
          {step.why ? (
            <span className="ag-chat-step-why">{step.why}</span>
          ) : (
            <>
              <code>{step.tool}</code>
              {step.arg && <span> {step.arg}</span>}
            </>
          )}
          {/* Keyed apart so the result comes in as its own line rather than
              overwriting the ellipsis in place. */}
          {step.out === undefined ? (
            <span key="wait" className="ag-chat-step-out">
              {" "}
              …
            </span>
          ) : (
            <span key="done" className="ag-chat-step-out">
              {" "}
              → {step.out}
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

/**
 * A deep research's plan while it runs: the parts the model set itself, each
 * ticked as it says it is done.
 *
 * Above the lookups, because it answers the question the lines below cannot —
 * how much is left. A check, not a strike-through: a part done is still worth
 * reading. Replaced whole on each update, so a part reworded is not a part
 * added.
 */
function Plan({ steps }: { steps: PlanStep[] }) {
  const t = useT();
  const done = steps.filter((step) => step.done).length;
  return (
    <ol className="ag-chat-plan" aria-label={t("chat.plan", { done, n: steps.length })}>
      {steps.map((step, i) => (
        <li key={i} data-done={step.done || undefined}>
          <span className="ag-chat-plan-mark" aria-hidden="true">
            {step.done && <Glyph name="check" size={12} />}
          </span>
          <span>{step.text}</span>
          {step.done && <span className="ag-sr"> {t("chat.plan_done")}</span>}
        </li>
      ))}
    </ol>
  );
}

/**
 * "Based on 2 earlier conversations", opened on press into the conversations
 * themselves: title, when, and the line that was quoted. Each one opens its
 * thread, because a reader told "as we discussed" wants to check what was.
 *
 * Above the answer rather than in its foot, and drawn while the answer is
 * still being written: what the model was handed is read before what it made
 * of it.
 */
function Recalled({
  recalled,
  onOpen,
}: {
  recalled: Earlier[];
  onOpen?: (cid: string) => void;
}) {
  const t = useT();
  const lang = useLang();
  const [open, setOpen] = useState(false);
  const uid = useId();
  const listId = `${uid}-recalled`;
  return (
    <div className="ag-chat-recall">
      <button
        type="button"
        className="ag-chat-meta-btn"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((was) => !was)}
      >
        <Glyph name="history" size={13} />
        {recalled.length === 1
          ? t("chat.recalled_one")
          : t("chat.recalled_n", { n: recalled.length })}
      </button>
      <ul className="ag-chat-recall-list" id={listId} hidden={!open}>
        {recalled.map((earlier) => (
          <li key={earlier.thread}>
            <button
              type="button"
              className="ag-chat-recall-item"
              disabled={!onOpen}
              title={t("chat.recalled_open")}
              onClick={() => onOpen?.(earlier.thread)}
            >
              <span className="ag-chat-recall-head">
                <span className="ag-chat-recall-title">
                  {earlier.title.trim() || t("chat.untitled")}
                </span>
                <span className="ag-chat-recall-when">{stamp(earlier.when, lang)}</span>
              </span>
              <span className="ag-chat-recall-snip">{earlier.snippet}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

type Undo = "idle" | "working" | "undone" | "gone" | "full" | "failed";

/** The memory screen's write that takes `change` back. */
export function undoMemory(change: Learned): Promise<unknown> {
  if (change.op === "added") return dropMemory(change.id);
  if (change.op === "updated")
    return editMemory(change.id, { text: change.before ?? change.text });
  return addMemory({ text: change.text, kind: change.kind });
}

/**
 * One change to the saved memories, said under the turn that made it, with
 * its undo: a memory added is deleted again, one forgotten is saved again,
 * one corrected gets its old words back. One learned unasked says so — the
 * reader never typed "remember", so the line is the only place they learn
 * that something was kept.
 *
 * The undo is a call to the memory screen's own routes, not a turn: taking
 * back a memory is not something to ask a model to do. Session-only, like
 * the clock — a reloaded turn offers the undo again, and pressing it on a
 * change that was already taken back says so (a 404) instead of failing.
 *
 * A memory added next to one it may clash with names that one, and offers
 * to let the new one replace it — the reader decides, nothing is merged
 * behind their back.
 */
function Change({
  change,
  quoted,
  onMemory,
}: {
  change: Learned;
  /** Name the memory: the bubble above has not already done so. */
  quoted: boolean;
  onMemory?: () => void;
}) {
  const t = useT();
  const [undo, setUndo] = useState<Undo>("idle");
  const [swap, setSwap] = useState<Undo>("idle");
  const related = change.op === "added" && change.related_id ? change.related_id : "";

  const replace = async () => {
    setSwap("working");
    try {
      await replaceMemory(change.id, related);
      setSwap("undone");
    } catch (failure) {
      setSwap(
        failure instanceof ApiError && failure.status === 404 ? "gone" : "failed",
      );
    }
  };

  const take = async () => {
    setUndo("working");
    try {
      await undoMemory(change);
      setUndo("undone");
    } catch (failure) {
      // Said as a toast and the line goes back to offering the undo where it
      // can still be tried: a memory already gone or a list full is not.
      setUndo("idle");
      if (failure instanceof ApiError && failure.status === 404)
        toast.warn(t("chat.mem_undo_gone"));
      else if (failure instanceof ApiError && failure.status === 409)
        toast.warn(t("chat.mem_full_note"));
      else toast.bad(t("chat.api_error"));
    }
  };

  const said = (() => {
    if (undo === "undone") {
      if (change.op === "added" && change.kind === "routine")
        return t("chat.mem_undone_routine");
      if (change.op === "added") return t("chat.mem_undone_added");
      if (change.op === "updated") return t("chat.mem_undone_updated");
      return t("chat.mem_undone_deleted");
    }
    if (change.op === "updated") return t("chat.mem_corrected");
    if (change.op === "deleted")
      return change.auto ? t("chat.mem_dropped") : t("chat.mem_forgotten");
    if (change.kind === "routine")
      return change.repeated
        ? t("chat.mem_routine_repeated", { n: change.repeated })
        : t("chat.mem_routine_added");
    return change.auto ? t("chat.mem_learned") : t("chat.mem_updated");
  })();
  return (
    <div className="ag-chat-memo">
      <span className="ag-chat-memo-said">
        <span className="ag-chat-memo-head">
          <Glyph name="memory" size={13} />
          {said}
        </span>
        {(quoted || change.auto) && (
          <span className="ag-chat-memo-text">«{change.text}»</span>
        )}
        {change.op === "updated" && change.before && undo !== "undone" && (
          <span className="ag-chat-memo-was">
            {t("chat.mem_was", { text: change.before })}
          </span>
        )}
        {related && undo === "idle" && swap !== "gone" && (
          <span className="ag-chat-memo-was">
            {swap === "undone"
              ? t("chat.mem_replaced")
              : t("chat.mem_related", { text: change.related_text ?? "" })}
          </span>
        )}
      </span>
      {undo === "working" ? (
        <Status label={t("chat.mem_undoing")} />
      ) : swap === "working" ? (
        <Status label={t("chat.mem_replacing")} />
      ) : (
        <span className="ag-chat-memo-acts">
          {related && undo === "idle" && (swap === "idle" || swap === "failed") && (
            <button
              type="button"
              className="ag-chat-meta-btn"
              onClick={() => void replace()}
            >
              {t("chat.mem_replace")}
            </button>
          )}
          {(undo === "idle" || undo === "failed") && swap !== "undone" && (
            <button
              type="button"
              className="ag-chat-meta-btn"
              onClick={() => void take()}
            >
              {t("chat.mem_undo")}
            </button>
          )}
          {onMemory && (
            <button type="button" className="ag-chat-meta-btn" onClick={onMemory}>
              {t("chat.mem_manage")}
            </button>
          )}
        </span>
      )}
      {undo === "gone" && <p className="ag-chat-hint">{t("chat.mem_undo_gone")}</p>}
      {undo === "full" && <p className="ag-chat-hint">{t("chat.mem_full_note")}</p>}
      {(undo === "failed" || swap === "failed") && (
        <p className="ag-chat-hint">{t("chat.api_error")}</p>
      )}
      {swap === "gone" && <p className="ag-chat-hint">{t("chat.mem_undo_gone")}</p>}
    </div>
  );
}

/** Every memory change a turn made, under it. */
function Changes({ turn, onMemory }: { turn: Stored; onMemory?: () => void }) {
  const learned = turn.learned ?? [];
  if (!learned.length) return null;
  return (
    <>
      {learned.map((change) => (
        // A turn that was only the command already quotes the memory in its
        // own words; one that went on to answer a question does not.
        <Change
          key={`${change.op}-${change.id}`}
          change={change}
          quoted={turn.action !== "memory"}
          onMemory={onMemory}
        />
      ))}
    </>
  );
}

const REASONS: RatingReason[] = ["made_up", "wrong", "missed", "other"];

type Rate = {
  vote: Rating | null;
  asking: boolean;
  thanked: boolean;
  failed: boolean;
  press: (vote: Rating) => void;
  explain: (reason: RatingReason | null, note: string) => Promise<void>;
  dismiss: () => void;
};

/**
 * Whether a turn carries thumbs: a finished answer the model wrote. The
 * walkthrough's lines are the app talking, not the model, and an answer
 * stored before answers had ids cannot be named — neither is offered.
 */
export function rates(turn: Stored): boolean {
  return (
    turn.role === "assistant" &&
    !!turn.id &&
    !turn.pending &&
    !turn.error &&
    !turn.guide
  );
}

/**
 * One answer's thumbs. Optimistic: the thumb fills on the press and goes
 * back if the write failed. A second press on the same thumb takes it back.
 * `onRated` tells the thread, so a re-render keeps the thumb.
 */
function useRate(turn: Stored, onRated?: (vote: Rating | null) => void): Rate {
  const lang = useLang();
  const [vote, setVote] = useState<Rating | null>(turn.rating ?? null);
  const [asking, setAsking] = useState(false);
  const [thanked, setThanked] = useState(false);
  const [failed, setFailed] = useState(false);
  const tid = turn.id ?? "";

  const press = (pressed: Rating) => {
    const was = vote;
    const next = was === pressed ? null : pressed;
    setVote(next);
    setAsking(next !== null);
    setThanked(false);
    setFailed(false);
    onRated?.(next);
    rateTurn(tid, { vote: next, lang }).catch(() => {
      setVote(was);
      onRated?.(was);
      setAsking(false);
      setThanked(false);
      setFailed(true);
    });
  };

  const explain = async (reason: RatingReason | null, note: string) => {
    if (!vote) return;
    setFailed(false);
    try {
      await rateTurn(tid, {
        vote,
        ...(reason ? { reason } : {}),
        note: note.trim(),
        lang,
      });
      setAsking(false);
      setThanked(true);
    } catch {
      setFailed(true);
    }
  };

  return {
    vote,
    asking,
    thanked,
    failed,
    press,
    explain,
    dismiss: () => setAsking(false),
  };
}

/**
 * Under the answer that followed "that is wrong" or "I do not understand": the
 * reader is asked once whether to report the one they meant. Nothing is sent
 * unless they say yes, and either way the offer is closed on the thread, so a
 * reload does not ask again.
 */
function ReportAsk({ offer }: { offer: ReportOffer }) {
  const t = useT();
  const lang = useLang();
  const [state, setState] = useState<"ask" | "busy" | "sent" | "closed" | "failed">(
    offer.done ? "closed" : "ask",
  );
  if (state === "closed") return null;
  const answer = (send: boolean) => {
    setState(send ? "busy" : "closed");
    reportTurn(offer.answer, { send, signal: offer.kind, lang }).then(
      () => setState(send ? "sent" : "closed"),
      (err: unknown) =>
        // 404: the answer is gone (a deleted thread); nothing left to report.
        setState(err instanceof ApiError && err.status === 404 ? "closed" : "failed"),
    );
  };
  if (state === "sent")
    return (
      <p className="ag-chat-hint" role="status">
        {t("chat.report_thanks")}
      </p>
    );
  return (
    <div className="ag-chat-report" role="group" aria-label={t("chat.report_ask")}>
      <span>{t("chat.report_ask")}</span>
      {state === "busy" ? (
        <Status label={t("chat.report_send")} />
      ) : (
        <>
          <button type="button" className="ag-chat-btn" onClick={() => answer(true)}>
            {t("chat.report_yes")}
          </button>
          <button type="button" className="ag-chat-link" onClick={() => answer(false)}>
            {t("chat.report_no")}
          </button>
        </>
      )}
      {state === "failed" && (
        <span className="ag-chat-hint">{t("chat.api_error")}</span>
      )}
    </div>
  );
}

/**
 * Copy an answer's text, on every finished answer. A button in the foot rather
 * than a hover affordance: a phone has no hover, and the long-press selection
 * it would fall back to cannot take a whole answer with its tables.
 */
function CopyAnswer({ text }: { text: string }) {
  const t = useT();
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (!done) return;
    const timer = window.setTimeout(() => setDone(false), 1600);
    return () => window.clearTimeout(timer);
  }, [done]);
  return (
    <>
      <button
        type="button"
        className="ag-chat-meta-btn ag-chat-thumb"
        aria-label={t("chat.copy")}
        title={t("chat.copy")}
        onClick={() => {
          navigator.clipboard?.writeText(text).then(
            () => setDone(true),
            () => {},
          );
        }}
      >
        <Glyph name={done ? "check" : "copy"} size={14} />
      </button>
      {/* Said aloud once; the glyph swap alone is silent. */}
      <span className="ag-sr" role="status">
        {done ? t("chat.copied") : ""}
      </span>
    </>
  );
}

/** The two thumbs, at the end of the foot. */
function Thumbs({ rate }: { rate: Rate }) {
  const t = useT();
  return (
    <>
      {(["up", "down"] as const).map((vote) => {
        const on = rate.vote === vote;
        return (
          <button
            key={vote}
            type="button"
            className={`ag-chat-meta-btn ag-chat-thumb${on ? " ag-chat-thumb-on" : ""}`}
            aria-pressed={on}
            aria-label={t(`chat.rate_${vote}`)}
            title={t(`chat.rate_${vote}`)}
            onClick={() => rate.press(vote)}
          >
            <Glyph name={on ? `thumb_${vote}_on` : `thumb_${vote}`} size={14} />
          </button>
        );
      })}
    </>
  );
}

/**
 * Under the foot: why a thumbs-down (a reason, then words), or what a
 * thumbs-up kept (words only) — then the thanks.
 */
function Why({ rate }: { rate: Rate }) {
  const t = useT();
  const uid = useId();
  const [reason, setReason] = useState<RatingReason | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  if (!rate.asking) {
    return (
      <>
        {rate.thanked && (
          <p className="ag-chat-hint" role="status">
            {t(rate.vote === "up" ? "chat.rate_thanks_up" : "chat.rate_thanks")}
          </p>
        )}
        {rate.failed && <p className="ag-chat-hint">{t("chat.api_error")}</p>}
      </>
    );
  }
  const up = rate.vote === "up";
  const ready = up ? !!note.trim() : !!reason;
  const send = async () => {
    if (!ready) return;
    setBusy(true);
    await rate.explain(up ? null : reason, note);
    setBusy(false);
  };
  return (
    <div className="ag-chat-why" role="group" aria-labelledby={`${uid}-why`}>
      <div className="ag-chat-why-head">
        <span id={`${uid}-why`}>{t(up ? "chat.rate_why_up" : "chat.rate_why")}</span>
        <button
          type="button"
          className="ag-chat-meta-btn ag-chat-icon"
          aria-label={t("chat.close")}
          onClick={rate.dismiss}
        >
          <Glyph name="close" size={14} />
        </button>
      </div>
      {!up && (
        <div className="ag-chat-why-chips">
          {REASONS.map((r) => (
            <ToggleChip key={r} on={reason === r} onClick={() => setReason(r)}>
              {t(`chat.rate_${r}`)}
            </ToggleChip>
          ))}
        </div>
      )}
      <textarea
        className="ag-chat-why-note"
        rows={2}
        maxLength={1000}
        placeholder={t(up ? "chat.rate_note_up" : "chat.rate_note")}
        aria-label={t(up ? "chat.rate_note_up" : "chat.rate_note")}
        value={note}
        onChange={(e) => setNote(e.target.value)}
      />
      {busy ? (
        <Status label={t("chat.rate_send")} />
      ) : (
        <button
          type="button"
          className="ag-chat-btn"
          disabled={!ready}
          onClick={() => void send()}
        >
          {t("chat.rate_send")}
        </button>
      )}
      {rate.failed && <p className="ag-chat-hint">{t("chat.api_error")}</p>}
    </div>
  );
}

/**
 * The reader's last question, open to be asked in other words.
 *
 * In the bubble it was sent from, not back in the composer: the composer may
 * already hold the next question, and the one being changed is the one in
 * front of the reader. Enter sends and shift-enter breaks the line, as in the
 * composer; Escape, or the same words again, leaves the exchange as it was.
 */
function Reword({
  text,
  onSend,
  onCancel,
}: {
  text: string;
  onSend: (text: string) => void;
  onCancel: () => void;
}) {
  const t = useT();
  const [draft, setDraft] = useState(text);
  const next = draft.trim();
  const field = useCallback((el: HTMLTextAreaElement | null) => {
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, []);
  const submit = () => (next && next !== text.trim() ? onSend(next) : onCancel());
  return (
    <form
      className="ag-chat-reword"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <textarea
        ref={field}
        className="ag-chat-reword-field"
        rows={Math.min(8, Math.max(2, draft.split("\n").length))}
        maxLength={4000}
        aria-label={t("chat.edit")}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            onCancel();
          } else if (
            event.key === "Enter" &&
            !event.shiftKey &&
            !event.nativeEvent.isComposing
          ) {
            event.preventDefault();
            submit();
          }
        }}
      />
      <div className="ag-chat-reword-acts">
        <button type="button" className="ag-chat-btn" onClick={onCancel}>
          {t("chat.cancel")}
        </button>
        <button type="submit" className="ag-chat-btn ag-chat-btn-on" disabled={!next}>
          {t("chat.send")}
        </button>
      </div>
    </form>
  );
}

/**
 * The button an answer on the walkthrough's thread earned by ending in a valid
 * `[[goto:<step>]]` — `guide.render_jump`, and a `navigate` call with `{step}`
 * on the wire.
 *
 * A button and not a navigation: the model proposes, the reader decides. The
 * marker itself never reaches the screen (the server withholds it while the
 * answer streams), and an id the model invented never becomes one of these —
 * it was checked against the registry before it was stored.
 */
function Jump({ step, onLeave }: { step: GuideStep; onLeave: () => void }) {
  const t = useT();
  const visit = useVisit(onLeave);
  return (
    <div className="ag-guide-acts ag-chat-goto">
      <button type="button" className="ag-chat-btn" onClick={() => visit(step)}>
        {t(step.cta_key ?? "guide.goto")}
      </button>
    </div>
  );
}

/**
 * The reader's own question, folded to its first lines when it runs long.
 *
 * A question the app wrote for them (a review handed to the chat, a pasted
 * statement) can fill the drawer before the answer even starts, and the
 * reader already knows what it says. Measured rather than counted: three
 * lines depend on the drawer's width and the markdown inside, so the fold
 * only offers itself when the box actually clipped something.
 */
const FOLD_LINES = 3;

function Folded({ text }: { text: string }) {
  const t = useT();
  const id = useId();
  const [open, setOpen] = useState(false);
  // null until measured: drawn folded, with no button yet.
  const [clipped, setClipped] = useState<boolean | null>(null);
  const box = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const check = () => {
      const style = getComputedStyle(el);
      const line =
        parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.5 || 0;
      // The fold hides everything past three lines; when that is a single
      // line, the button would take the room it frees, so show it all.
      setClipped(el.scrollHeight > line * FOLD_LINES + line + 1);
    };
    check();
    if (typeof ResizeObserver === "undefined") return;
    const seen = new ResizeObserver(check);
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  return (
    <>
      <div
        id={id}
        ref={open ? undefined : box}
        className={open || clipped === false ? undefined : "ag-chat-fold"}
        data-clipped={!open && clipped === true ? "" : undefined}
      >
        <Markdown text={prose(text)} />
      </div>
      {(open || clipped === true) && (
        <button
          type="button"
          className="ag-chat-more"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((was) => !was)}
        >
          {t(open ? "chat.show_less" : "chat.show_more")}
        </button>
      )}
    </>
  );
}

/**
 * An answer holding a table of more than three columns: the width a 380px
 * column cuts into a sideways scroll. Read off the markdown's header rule.
 */
export function wideTable(text: string): boolean {
  return text
    .split("\n")
    .some(
      (line) =>
        /^\s*\|?\s*:?-{3,}/.test(line) &&
        line.split("|").filter((c) => c.trim()).length > 3,
    );
}

/** Refusals about today's free allowance: the way past them is a key. */
const QUOTA = new Set([
  "chat.free_cap",
  "chat.free_cap_global",
  "chat.free_cap_trial",
  "chat.free_exhausted",
  "chat.free_ineligible",
]);

/** Refusals from the provider itself: the way on is another AI. */
const PROVIDER = new Set(["chat.invalid_key", "chat.no_credits", "chat.provider_busy"]);

/**
 * A turn that did not get its answer, in the answer's place.
 *
 * One anatomy for every way it fails: a neutral bubble (red and green are the
 * prices'), a sentence on what happened to the question, a mono line with the
 * technical cause for whoever reports it, and two buttons at most — the
 * obvious way on, and the way out. Yellow is the one status colour, for the
 * two that are waits rather than failures: the burst wall and the allowance.
 */
function Failed({
  turn,
  cap,
  when,
  provider,
  providerName,
  onRetry,
  onDrop,
  switchTo,
  onSwitch,
  onPickAi,
  onMemory,
  onReport,
}: {
  turn: Stored;
  cap: number | null;
  when: string;
  provider?: string;
  /** The provider's name, for a refusal that names it. */
  providerName?: string;
  onRetry: () => void;
  onDrop?: () => void;
  onReport?: () => void;
  switchTo: { id: string; label: string }[];
  onSwitch?: (provider: string) => void;
  onPickAi?: () => void;
  onMemory?: () => void;
}) {
  const t = useT();
  const error = turn.error ?? "";
  const quota = QUOTA.has(error);
  // A busy free chain always counts down; one restored without its wait
  // says to come back, never the allowance wall `capMessage` falls back to.
  const waiting = turn.wait !== undefined || error === "chat.free_busy";
  const cause = [provider, error.replace(/^chat\./, ""), when]
    .filter(Boolean)
    .join(" · ");
  const acts: { key: string; label: string; run: () => void }[] = [];
  const drop = onDrop
    ? { key: "drop", label: t("chat.error_drop"), run: onDrop }
    : null;
  // A failed attachment has no question to ask again — Retry would re-send
  // the exchange above it, which was answered. Its way on is attaching the
  // file again, so it only offers the way out.
  if (turn.action === "import") {
    if (drop) acts.push(drop);
    if (onReport)
      acts.push({ key: "report", label: t("chat.import_report"), run: onReport });
  } else if (quota) {
    if (onPickAi)
      acts.push({ key: "key", label: t("chat.free_add_key"), run: onPickAi });
    if (drop) acts.push(drop);
  } else {
    acts.push({
      key: "retry",
      label: t(waiting ? "chat.retry_now" : "chat.retry"),
      run: onRetry,
    });
    // Another provider that could answer this minute beats discarding: the
    // one that failed may stay down a while. Only on the newest turn, the one
    // the panel lets the reader act on.
    // Never the provider that just refused: "Try with Gemini" under
    // "Gemini is overloaded" is the same wall again.
    const other =
      onDrop && onSwitch ? switchTo.find((p) => p.id !== provider) : undefined;
    if (other && !waiting) {
      acts.push({
        key: "switch",
        label: t("chat.try_with", { provider: other.label }),
        run: () => onSwitch?.(other.id),
      });
    } else if (PROVIDER.has(error) && onPickAi) {
      acts.push({ key: "pick", label: t("chat.pick_ai"), run: onPickAi });
    } else if (drop) acts.push(drop);
  }
  return (
    <div className="ag-chat-turn ag-chat-assistant">
      <div
        className="ag-chat-bubble ag-chat-bad"
        data-tone={quota || waiting ? "wait" : undefined}
      >
        {quota && <p className="ag-chat-fail-title">{t("chat.quota_title")}</p>}
        <p className="ag-chat-p">
          {waiting ? (
            <Countdown error={error} wait={turn.wait ?? 0} onRetry={onRetry} />
          ) : (
            capMessage(t, error, cap, providerName)
          )}
        </p>
        {/* A memory command before the question was carried out whether or
            not the question was answered, so the refusal still says what was
            saved. */}
        <Changes turn={turn} onMemory={onMemory} />
        {cause && <p className="ag-chat-fail-cause">{cause}</p>}
        {acts.length > 0 && (
          <div className="ag-chat-fail-acts">
            {acts.map((act, i) => (
              <button
                key={act.key}
                type="button"
                className={i === 0 ? "ag-chat-btn ag-chat-btn-cta" : "ag-chat-btn"}
                onClick={act.run}
              >
                {act.label}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function Turn({
  turn,
  skills,
  providers,
  cap,
  onRetry,
  onDrop,
  switchTo = [],
  onSwitch,
  onPickAi,
  onWiden,
  onDecide,
  onUndo,
  onLeave,
  onPress,
  onOpenThread,
  onMemory,
  askRating,
  onRated,
  onRegenerate,
  onEdit,
  onShare,
  onReport,
  walk,
  fresh,
}: {
  turn: Stored;
  skills: SkillInfo[];
  /** The offered backends, to name the two in a failover by brand. */
  providers: { id: string; label: string }[];
  /** Today's free allowance, for the refusals that name it. */
  cap: number | null;
  onRetry: () => void;
  /**
   * Take a refused turn off the thread — "Discard question" beside Retry.
   * Absent: nothing to offer.
   */
  onDrop?: () => void;
  /**
   * The other providers that could answer right now, offered on a refusal as
   * "Try with …" — the one that failed may stay down for a while, and the
   * reader should not have to find the settings screen to get past it.
   */
  switchTo?: { id: string; label: string }[];
  onSwitch?: (provider: string) => void;
  /** Open the settings screen, for a model or a key not offered here. */
  onPickAi?: () => void;
  /** Widen the drawer for a table it is too narrow for. Absent: wide enough. */
  onWiden?: () => void;
  /** Answer a proposal card. Absent: its buttons are not drawn. */
  onDecide?: (id: string, approved: boolean, edits?: Edits) => Promise<string | null>;
  /** Take back a ledger edit a card made. Absent: no Undo is drawn. */
  onUndo?: (id: string) => Promise<string | null>;
  /** The drawer stepping aside for the page a link opened, on a phone. */
  onLeave?: () => void;
  /** A press on one of the answer's surfaces. Absent: they draw, inert. */
  onPress?: (activity: string, action: A2uiAction) => Promise<boolean>;
  /** Open an earlier conversation the answer was handed. */
  onOpenThread?: (cid: string) => void;
  /** Open the memory screen. Absent: the memory line offers only its undo. */
  onMemory?: () => void;
  /** This turn carries thumbs (`rates`). */
  askRating?: boolean;
  /** The reader's vote on this turn changed. */
  onRated?: (vote: Rating | null) => void;
  /** Ask again: only the newest finished answer gets one. */
  onRegenerate?: () => void;
  /** Ask this question in other words: only the newest one gets it. */
  onEdit?: (text: string) => void;
  /** Open the share sheet for this answer. Absent: nothing to name. */
  onShare?: () => void;
  /**
   * "Something wrong? Report it" under an import's note or failure: the
   * feedback dialog, offering the statement it was about. Absent: not one.
   */
  onReport?: () => void;
  /** Part of the exchange being asked now: it comes in rather than appears. */
  fresh?: boolean;
  /** The walkthrough, for a turn it wrote. Absent: no guide on this server. */
  walk?: {
    state: GuideState;
    onNext: () => Promise<GuideState>;
    onSkip: () => void;
    onLeave: () => void;
  } | null;
}) {
  const t = useT();
  const lang = useLang();
  const mine = turn.role === "user";
  const shots = mine ? (turn.screenshots ?? []) : [];
  const docs = mine ? (turn.documents ?? []) : [];
  const [rewording, setRewording] = useState(false);
  // Offered while the question is the thread's last; gone, the field goes too.
  const editing = rewording && mine && !!onEdit;
  const asking =
    !turn.pending &&
    !!onDecide &&
    (turn.tool_calls ?? []).some(
      (call) =>
        call.name === "confirm_action" &&
        !["done", "undone", "cancelled"].includes(call.state ?? ""),
    );
  const lens = turn.skills.length
    ? t("chat.lens", {
        skills: turn.skills
          .map((id) => skillName(t, id, skills.find((s) => s.id === id)?.name))
          .join(" · "),
      })
    : "";
  // A turn this session watched has its clock; a background one, its filing.
  const when = turn.ts ? clock(turn.ts, lang) : turn.at ? filed(turn.at, lang) : "";
  const spent = took(turn.took);
  const rate = useRate(turn, onRated);
  // The thread decides which turns ask (`rates`); this only refuses one that
  // could not be named.
  const rateable = !!askRating && !mine && !turn.pending && !!turn.id && !turn.guide;
  const copyable = !mine && !turn.pending && !turn.guide && !!turn.content;
  const copyMine = mine && !turn.pending && !!turn.content && !editing;
  // A link names the answer by its id, so one stored before answers had ids
  // cannot go out; nor can a refusal, which never reaches here.
  const shareable = copyable && !!turn.id && !!onShare;
  const report = !mine && !turn.pending && !!onReport;
  // One provider answered for another. Session-only: a stored turn records
  // neither, so a reloaded thread names nobody rather than naming today's
  // head of the chain.
  const fallback =
    turn.by && turn.chose && turn.by !== turn.chose
      ? t("chat.fallback_note", {
          provider: providerLabel(providers, turn.by),
          chosen: providerLabel(providers, turn.chose),
        })
      : "";

  if (turn.error) {
    // A provider's own refusal names the provider that refused — the reader's
    // key behind a spent free chain — not the one the turn was sent to.
    const refused = PROVIDER.has(turn.error)
      ? turn.by || turn.chose
      : (turn.chose ?? turn.by);
    return (
      <Failed
        turn={turn}
        cap={cap}
        when={when}
        provider={refused}
        providerName={refused ? providerLabel(providers, refused) : ""}
        onRetry={onRetry}
        onDrop={onDrop}
        switchTo={switchTo}
        onSwitch={onSwitch}
        onPickAi={onPickAi}
        onMemory={onMemory}
        onReport={onReport}
      />
    );
  }

  return (
    <div
      className={[
        "ag-chat-turn",
        mine ? "ag-chat-mine" : "ag-chat-assistant",
        fresh && "ag-chat-turn-in",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {(lens || (!mine && (turn.recalled?.length ?? 0) > 0)) && (
        <div className="ag-chat-from">
          {lens && <span className="ag-chat-lens">{lens}</span>}
          {!mine && (turn.recalled?.length ?? 0) > 0 && (
            <Recalled recalled={turn.recalled ?? []} onOpen={onOpenThread} />
          )}
        </div>
      )}
      {/* A transcript is the reader's own words at one remove: Whisper
          mishears a ticker now and then, and a question that reads oddly
          should say why before its author blames the answer. */}
      {turn.spoken && <Badge>{t("chat.voice_badge")}</Badge>}
      {/* An answer that breaks off mid-sentence reads as the model losing the
          thread. Said plainly, it reads as what it was. */}
      {turn.stopped && <Badge>{t("chat.stopped_badge")}</Badge>}
      {!mine && (turn.arguing?.length || turn.debate?.length) ? (
        <Debate sides={turn.pending ? (turn.arguing ?? []) : (turn.debate ?? [])} />
      ) : null}
      {shots.length > 0 && <Pictures readings={shots} />}
      {docs.length > 0 && <DocNames docs={docs} />}
      {/* A proposal waiting for its answer is one card: the question, what it
          would write and the buttons that settle it. */}
      <div className={asking ? "ag-chat-ask" : undefined}>
        <div className="ag-chat-bubble">
          {mine ? (
            editing ? (
              <Reword
                text={turn.content}
                onSend={(text) => {
                  setRewording(false);
                  onEdit?.(text);
                }}
                onCancel={() => setRewording(false)}
              />
            ) : turn.content ? (
              <Folded text={turn.content} />
            ) : null
          ) : (
            // An answer announced once, when it is finished. `aria-busy` holds
            // the region quiet while the tokens land — a polite region that
            // fired on every animation frame of a stream would read the answer
            // to itself, word by word, and never reach the end of it.
            <div aria-live="polite" aria-busy={!!turn.pending}>
              {turn.content ? (
                <Markdown
                  text={turn.guide ? unshortcode(turn.content) : prose(turn.content)}
                />
              ) : turn.stopped ? (
                // Stopped before a single word arrived. The thread on disk holds
                // neither the question nor the silence, so this line is all
                // there is to show for it — and it is truer than an empty
                // bubble.
                <p className="ag-chat-p">{t("chat.stopped_note")}</p>
              ) : null}
            </div>
          )}
          {turn.pending && !turn.content && <Working phase={turn.phase} />}
          {turn.pending && (turn.plan?.length ?? 0) > 0 && (
            <Plan steps={turn.plan ?? []} />
          )}
          {turn.pending && (turn.live?.length ?? 0) > 0 && (
            <Live steps={turn.live ?? []} />
          )}
        </div>
        {fallback && <p className="ag-chat-hint">{fallback}</p>}
        {!turn.pending && <Changes turn={turn} onMemory={onMemory} />}
        {!turn.pending && (turn.activities?.length ?? 0) > 0 && (
          <NumbersIn lang={figuresIn(turn.content, lang)}>
            <Surfaces activities={turn.activities ?? []} onPress={onPress} />
          </NumbersIn>
        )}
        {!turn.pending &&
          (turn.tool_calls ?? []).map((call) => {
            if (call.name === "confirm_action") {
              const form = turn.activities?.find(
                (shown) => shown.id === `form_${call.id}` && shown.type === "a2ui",
              );
              return (
                <ActionCard
                  key={call.id}
                  call={call}
                  form={form?.content.messages}
                  onDecide={onDecide}
                  onUndo={onUndo}
                />
              );
            }
            if (call.name !== "navigate") return null;
            if (typeof call.args.step === "string") {
              const step = walk?.state.steps.find((s) => s.id === call.args.step);
              return step && walk ? (
                <Jump key={call.id} step={step} onLeave={walk.onLeave} />
              ) : null;
            }
            return typeof call.args.page === "string" ? (
              <PageLink
                key={call.id}
                args={call.args}
                onLeave={onLeave ?? (() => {})}
              />
            ) : null;
          })}
      </div>
      {walk &&
        turn.guide &&
        !turn.guide.state &&
        (() => {
          const step = walk.state.steps.find((s) => s.id === turn.guide?.step);
          return step ? (
            <GuideCard
              step={step}
              guide={walk.state}
              onNext={walk.onNext}
              onSkip={walk.onSkip}
              onLeave={walk.onLeave}
            />
          ) : null;
        })()}
      {(turn.web.length > 0 ||
        when ||
        spent ||
        shots.length > 0 ||
        docs.length > 0 ||
        (turn.steps?.length ?? 0) > 0 ||
        rateable ||
        copyable ||
        copyMine ||
        onRegenerate ||
        (mine && onEdit) ||
        report) && (
        <div className="ag-chat-foot">
          {turn.web.length > 0 && (
            <Sources web={turn.web} onLeave={onLeave ?? (() => {})} />
          )}
          {/* The cost rides on the trace counter for an answer, so the clock
              beside it only says when. */}
          {!mine && !turn.pending && <Trace steps={turn.steps ?? []} spent={spent} />}
          {when && <span className="ag-chat-clock">{when}</span>}
          {shots.length > 0 && <Shots readings={shots} />}
          {docs.length > 0 && <Docs docs={docs} />}
          {report && (
            <button type="button" className="ag-chat-link" onClick={onReport}>
              {t("chat.import_report")}
            </button>
          )}
          {onWiden && copyable && wideTable(turn.content) && (
            <button type="button" className="ag-chat-link" onClick={onWiden}>
              {t("chat.see_wide")}
            </button>
          )}
          {mine && (copyMine || (onEdit && !editing)) && (
            <span className="ag-chat-thumbs">
              {copyMine && <CopyAnswer text={turn.content} />}
              {onEdit && !editing && (
                <button
                  type="button"
                  className="ag-chat-meta-btn ag-chat-thumb"
                  aria-label={t("chat.edit")}
                  title={t("chat.edit")}
                  onClick={() => setRewording(true)}
                >
                  <Glyph name="edit" size={14} />
                </button>
              )}
            </span>
          )}
          {(copyable || rateable || onRegenerate) && (
            <span className="ag-chat-thumbs">
              {copyable && <CopyAnswer text={turn.content} />}
              {shareable && (
                <button
                  type="button"
                  className={`ag-chat-meta-btn ag-chat-thumb${turn.shares?.length ? " ag-chat-thumb-on" : ""}`}
                  aria-label={t(
                    turn.shares?.length ? "chat.share_shared" : "chat.share",
                  )}
                  title={t(turn.shares?.length ? "chat.share_shared" : "chat.share")}
                  onClick={onShare}
                >
                  <Glyph name="share" size={14} />
                </button>
              )}
              {rateable && <Thumbs rate={rate} />}
              {onRegenerate && (
                <button
                  type="button"
                  className="ag-chat-meta-btn ag-chat-thumb"
                  aria-label={t("chat.regenerate")}
                  title={t("chat.regenerate")}
                  onClick={onRegenerate}
                >
                  {/* A ring drawn inside 16 of its 24 units: at the thumbs'
                      14px it reads a size smaller than they do. */}
                  <Glyph name="refresh" size={18} />
                </button>
              )}
            </span>
          )}
        </div>
      )}
      {rateable && <Why rate={rate} />}
      {!mine && !turn.pending && !turn.error && turn.report && (
        <ReportAsk offer={turn.report} />
      )}
    </div>
  );
}
