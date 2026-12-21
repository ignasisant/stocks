/**
 * The drawer's state: which thread is open, what is in it, and what is being
 * written into it right now.
 *
 * It lives above the panel rather than inside it, so closing the drawer never
 * cancels an answer: the fetch, the reader and the turn being assembled all
 * belong to a hook the shell keeps mounted, and re-opening shows the answer
 * that carried on without anyone watching. Stopping is the one thing that
 * does cancel it, and it is a press, not a side effect of closing a panel.
 *
 * Nothing here is a cache. A completed turn is refetched — the list for its
 * auto-generated title and its message count, the state for what the turn just
 * spent — because both are decided on the server and a client that guessed
 * either would eventually disagree with the next reload.
 *
 * Provider keys are deliberately not handled here. This module is in the shell
 * chunk that every reader pays for, and the key form is opened by perhaps one
 * of them: `Settings.tsx` calls `storeKey`/`forgetKey` itself and hands the
 * state it gets back to `apply`.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../shell/api";
import { useLang } from "../shell/i18n";
import { announceChange, type Brief } from "../shell/assistant";
import { useRoute } from "../shell/router";
import {
  asBase64,
  commitAttachment,
  dropThread,
  editThread,
  readState,
  readAttachment,
  readThread,
  pressSurface,
  readThreads,
  rejoin,
  run,
  runInput,
  saveSettings,
  startThread,
  stopRun,
  undoProposal,
} from "./api";
import {
  advanceGuide,
  finishGuide,
  readGuide,
  startGuide,
  syncGuide,
  type GuideState,
} from "./guide";
import { lastSeen, markSeen, onTopic, stale } from "./fresh";
import { useLanded } from "./landed";
import { openOrBack, type Opened } from "./opening";
import { nameOf, reportUnreadable } from "../pages/import/api";
import type { Row as PageRow } from "../pages/import/api";
import { kindsOf, moneyOf, writtenRows } from "../pages/import/tally";
import type { Receipt } from "./Receipt";
import type { A2uiAction } from "./a2ui";
import type {
  Arguing,
  ChatState,
  Conversation,
  Doc,
  Done,
  Edits,
  ImportRow,
  Preview,
  Proposal,
  LiveStep,
  Meta,
  PlanStep,
  Rating,
  ShareLink,
  Recalled,
  SettingsPatch,
  Thread,
  ToolCall,
  Turn,
} from "./types";

const blank = (role: string, content: string): Turn => ({
  role,
  content,
  skills: [],
  web: [],
  action: null,
});

/**
 * The file an import turn is about, and how it was read: what "Report a
 * problem" offers to send with the report (`shell/report.ts`).
 */
export interface Statement {
  name: string;
  blob: Blob;
  platform: string;
}

/** An attachment that came to nothing, as the bubble that says why. */
const attachFailure = (error: string, wait?: number): Turn => ({
  role: "assistant",
  content: "",
  skills: [],
  web: [],
  action: "import",
  error,
  wait,
  ts: Date.now(),
});

/** The turn's calls with one proposal's card moved to where it now stands. */
const settled = (
  calls: ToolCall[] | undefined,
  offer: Proposal,
): ToolCall[] | undefined =>
  calls?.map((call) =>
    call.id === offer.id
      ? {
          ...call,
          args: {
            kind: offer.kind,
            ticker: offer.ticker,
            args: offer.args,
            ...(offer.book
              ? {
                  book: {
                    summary: offer.book.summary,
                    change: offer.book.change,
                    ...(offer.book.fill ? { fill: true } : {}),
                  },
                }
              : {}),
          },
          state: offer.state,
        }
      : call,
  );

/** A trade form (`book.fill`) still waiting, other than the card `except`. */
const isOpenForm = (call: ToolCall, except: string): boolean =>
  call.id !== except &&
  call.state === "pending" &&
  !!(call.args.book as { fill?: unknown } | undefined)?.fill;

/** What a run says as it is written, as `track` paints it into the turn. */
type Listeners = {
  meta: (meta: Meta) => void;
  text: (chunk: string) => void;
  phase: (phase: string) => void;
  tool: (line: LiveStep) => void;
  side: (side: Arguing) => void;
  recalled: (recalled: Recalled[]) => void;
  plan: (plan: PlanStep[]) => void;
  /** The model died mid-answer and another writes it again: drop the words. */
  restart: () => void;
};

/** The request that opens a run's stream: `run` for a question, or `rejoin`. */
type Opener = (signal: AbortSignal, on: Listeners) => Promise<Done>;

/**
 * Times a dropped stream is followed again before the turn is given up, and
 * the wait before each. Long enough, all told, to ride out a server restart:
 * the next process picks a run back up once its old one has been silent a
 * few seconds (`chat/checkpoint.py`), and the rejoin is what asks it to.
 */
const REJOINS = 6;
const rejoinWait = (tries: number) => (tries ? Math.min(1000 * 2 ** tries, 10_000) : 0);

/** Away this long, a stream still open is not trusted to be alive. */
const AWAY_MS = 15_000;

/** The ending a stopped run is logged with (`routes/chat/turns.py` STOPPED). */
const STOPPED = "chat.stopped";

/** Whether this turn is one the server never stored — a refusal or a stop. */
const unfiled = (turn: Turn | undefined): boolean =>
  !!turn && turn.role === "assistant" && (!!turn.error || !!turn.stopped);

export type Chat = ReturnType<typeof useChat>;

/** A statement being parsed into a card, or the card's rows being written. */
export type Work =
  | { kind: "reading"; filename: string }
  | { kind: "importing"; filename: string; n: number };

export function useChat(live: boolean) {
  const lang = useLang();
  // Where the reader is, told to the model with every question
  // (`chat.engine.view_context`). The Ticker page's company is its
  // `?ticker=` (the page writes its default there when the URL has none), and
  // no other page has a single company in focus, so no other page names one:
  // a symbol left over in some other page's URL is not what "this" means.
  const route = useRoute();
  const view = route.page;
  const focus =
    route.page === "ticker"
      ? (route.params.get("ticker") ?? route.params.get("symbol") ?? "").trim()
      : "";
  // The open tab of a page that has them (`?tab=`), so "what is this column?"
  // on the Fees tab is about fees. The server keeps it only when the page
  // lists that tab (`chat/navigate.py` TAB_LABELS); anything else is dropped.
  const tab = (route.params.get("tab") ?? "").trim();
  const [state, setState] = useState<ChatState | null>(null);
  const [threads, setThreads] = useState<Conversation[] | null>(null);
  // The list as last read, for callbacks that must not change with it.
  const threadsRef = useRef<Conversation[] | null>(null);
  useEffect(() => {
    threadsRef.current = threads;
  }, [threads]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [model, setModel] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  // The statement waiting on its button, and the file being read into one.
  // Session-only on purpose: the preview card is not a turn, so a reload
  // leaves the note the server filed and drops the card, because the uploaded
  // bytes are never kept anywhere.
  const [preview, setPreview] = useState<Preview | null>(null);
  // Which of the two waits a statement is in, and on which file — the drawer
  // says so while it lasts, because the clip going grey is not an answer.
  const [work, setWork] = useState<Work | null>(null);
  const reading = work !== null;
  // A thread being fetched: its turns are cleared first, and without this the
  // gap between the two reads as an empty thread, starters and all.
  const [opening, setOpening] = useState(false);
  // Bumped by every batch this drawer writes. The broker-move repair below
  // the thread is a question about the ledger, and the ledger just changed.
  const [imported, setImported] = useState(0);
  // The last assistant import's receipt, while it is still the one to undo.
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  // Where the walkthrough is. The server owns it; this is the last answer.
  const [guide, setGuide] = useState<GuideState | null>(null);

  // Chunks are collected and written once a frame. A fast provider sends
  // hundreds of them in a few seconds, and a setState per chunk re-renders the
  // whole thread that often — which is how a streaming answer ends up slower
  // to read than a blocking one.
  const pending = useRef("");
  const frame = useRef(0);
  // The turn in flight, so that Stop has something to pull on.
  const flight = useRef<AbortController | null>(null);
  // The run it is, so Stop can name it to the server (`stopRun`).
  const runId = useRef<string | null>(null);
  // Set by Stop, so the abort reads as the reader's own rather than as a
  // stream cut from under them, which is followed again (`track`).
  const stopping = useRef(false);
  // Bumped by `detach`: a run followed under an older one writes nothing.
  const generation = useRef(0);
  // The open thread, for callbacks that must not change with it.
  const activeRef = useRef<string | null>(null);
  useEffect(() => {
    activeRef.current = activeId;
  }, [activeId]);
  // The statement on the card, held while the card is up: a corrected column
  // mapping reads it again, and the server keeps no copy to read.
  const staged = useRef<File | null>(null);
  // The statement each import turn of this session was about. Beside the
  // turns, never on them: a thread is shelved to IndexedDB to paint fast, and
  // a statement has no business sitting there. A reload or a re-read thread
  // forgets them, and the report then goes without the file.
  const statements = useRef(new WeakMap<Turn, Statement>());
  const about = useCallback((turn: Turn, statement: Statement): Turn => {
    statements.current.set(turn, statement);
    return turn;
  }, []);
  const statementOf = useCallback(
    (turn: Turn): Statement | undefined => statements.current.get(turn),
    [],
  );

  const refresh = useCallback(async () => {
    const [next, list] = await Promise.all([readState(), readThreads()]);
    setState(next);
    setThreads(list);
    return list;
  }, []);

  // Another thread still being answered: the list is read again until it
  // lands, and the thread is marked unread (`landed.ts`).
  const poll = useCallback(() => {
    readThreads().then(setThreads, () => {});
  }, []);
  const { unread, notice, dismiss: dismissNotice } = useLanded(threads, activeId, poll);

  // Where the walkthrough is, read once when the drawer first opens — it moves
  // only when the reader moves it, and every move answers with the new state.
  // Beside the opening read, never in its way: a server without it simply has
  // no walkthrough.
  const guideRead = useRef<Promise<GuideState | null> | null>(null);
  useEffect(() => {
    if (!live || guideRead.current) return;
    guideRead.current = readGuide().then(
      (next) => {
        setGuide(next);
        return next;
      },
      () => {
        setGuide(null);
        return null;
      },
    );
  }, [live]);

  /**
   * Whether `open` was left long enough ago to start on a new thread instead
   * (`fresh.ts`). Asks the walkthrough only when the answer is yes: a guide
   * still under way keeps its thread.
   */
  const leftLongAgo = useCallback(async (open: Conversation | undefined) => {
    const seen = lastSeen();
    if (!stale(open, seen, Date.now())) return false;
    const now = await (guideRead.current ?? Promise.resolve(null));
    return stale(open, seen, Date.now(), now?.active ? now.thread : null);
  }, []);

  // Set by `hold`: this open of the drawer is for something in particular —
  // a thread, a question, a statement, the guide — and is not started blank.
  // Cleared when the drawer shuts.
  const held = useRef(false);
  const hold = useCallback(() => {
    held.current = true;
  }, []);

  /**
   * The same question asked now of the thread on screen, from what is already
   * in hand: a page's question sent on reopening goes to a new thread rather
   * than under one the reader left yesterday.
   */
  const leftBehind = useCallback(() => {
    const open = threadsRef.current?.find((c) => c.id === activeRef.current);
    return stale(open, lastSeen(), Date.now(), guide?.active ? guide.thread : null);
  }, [guide]);

  const write = useCallback((edit: (turn: Turn) => Turn) => {
    setTurns((list) => {
      const last = list[list.length - 1];
      if (!last) return list;
      return [...list.slice(0, -1), edit(last)];
    });
  }, []);

  const flush = useCallback(() => {
    const chunk = pending.current;
    pending.current = "";
    frame.current = 0;
    if (chunk) write((turn) => ({ ...turn, content: turn.content + chunk }));
  }, [write]);

  /** Drop the frame loop and hand back whatever it was still holding. */
  const settle = useCallback(() => {
    if (frame.current) cancelAnimationFrame(frame.current);
    frame.current = 0;
    const tail = pending.current;
    pending.current = "";
    return tail;
  }, []);

  /**
   * Leave the run this tab is following without stopping it: the reader
   * opened another thread. The answer goes on being written on the server,
   * onto the thread it was asked on (which shows it again on return, as
   * `running`), and none of its words may land in the thread opened instead.
   */
  const detach = useCallback(() => {
    if (!flight.current) return;
    // Marked here rather than left to the next read of the list, so the row
    // says it at once and the watch for its landing starts now.
    const left = activeRef.current;
    if (left)
      setThreads((list) =>
        list ? list.map((c) => (c.id === left ? { ...c, answering: true } : c)) : list,
      );
    generation.current += 1;
    flight.current.abort();
    flight.current = null;
    runId.current = null;
    settle();
    setBusy(false);
  }, [settle]);

  /**
   * Follow run `rid` into the last turn until it ends, and write how it ended.
   *
   * `first` opens it: the POST for a question, or a `rejoin` for a thread
   * found still being answered. The server answers whether anyone reads or not
   * (`api/runs.py`), so a stream that drops with no ending — a phone that slept,
   * a tab back from the background — is followed again from its first event
   * rather than given up on, and a run the server has since forgotten leaves
   * the thread on disk as the answer.
   */
  const track = useCallback(
    async (
      rid: string,
      first: Opener,
      started: number,
      chose: string | null,
      rejoined = false,
    ) => {
      const gen = generation.current;
      const mine = () => gen === generation.current;
      const on: Listeners = {
        meta: (meta) => {
          setModel(meta.model);
          write((turn) => ({
            ...turn,
            skills: meta.skills,
            by: meta.provider,
            ...(chose ? { chose } : {}),
          }));
        },
        text: (chunk) => {
          pending.current += chunk;
          if (!frame.current) frame.current = requestAnimationFrame(flush);
        },
        phase: (phase) => write((turn) => ({ ...turn, phase })),
        tool: (line) =>
          write((turn) => ({
            ...turn,
            live: turn.live?.some((known) => known.id === line.id)
              ? turn.live.map((known) => (known.id === line.id ? line : known))
              : [...(turn.live ?? []), line],
          })),
        side: (side) =>
          write((turn) => ({
            ...turn,
            arguing: turn.arguing?.some((known) => known.id === side.id)
              ? turn.arguing.map((known) => (known.id === side.id ? side : known))
              : [...(turn.arguing ?? []), side],
          })),
        recalled: (recalled) => write((turn) => ({ ...turn, recalled })),
        plan: (plan) => write((turn) => ({ ...turn, plan })),
        restart: () => {
          settle();
          write((turn) => ({ ...turn, content: "" }));
        },
      };
      // Stopped, not failed. The words that arrived are kept and marked as cut
      // short; the server recorded none of it, so the thread is unchanged and
      // only the spent allowance is worth re-reading.
      const cut = async () => {
        const tail = settle();
        write((turn) => ({
          ...turn,
          content: turn.content + tail,
          pending: false,
          phase: undefined,
          live: undefined,
          plan: undefined,
          arguing: undefined,
          stopped: true,
          ts: Date.now(),
          took: (Date.now() - started) / 1000,
        }));
        await refresh().catch(() => {});
      };
      const fail = (error: string, wait?: number) => {
        settle();
        write((turn) => ({
          ...turn,
          pending: false,
          phase: undefined,
          live: undefined,
          plan: undefined,
          arguing: undefined,
          error,
          ...(wait !== undefined ? { wait } : {}),
        }));
      };
      setBusy(true);
      runId.current = rid;
      stopping.current = false;
      let open = first;
      let control: AbortController | null = null;
      try {
        for (let tries = 0; ; tries++) {
          control = new AbortController();
          flight.current = control;
          let done: Done | null = null;
          try {
            done = await open(control.signal, on);
          } catch (failure) {
            if (!mine()) return;
            if (stopping.current) return await cut();
            if (failure instanceof ApiError) {
              // Forgotten: ended a while ago, or the server restarted. What
              // the thread on disk holds is the answer, if there is one.
              if (failure.status === 404 && (rejoined || open !== first))
                return await recover();
              // The burst wall (`web/ratelimit.allow`). Not a fault, and not
              // unfiled forever either: Retry lands once the window moves.
              if (failure.status === 429)
                return fail("chat.rate_limited", failure.retryAfter);
              return fail("chat.api_error");
            }
            // The network, or a tab back from sleep: follow it again.
          }
          if (!mine()) return;
          if (done && !done.lost) return await finish(done);
          if (tries >= REJOINS) return fail("chat.api_error");
          // A rejoin replays the run from its first event: start the turn over.
          settle();
          write((turn) => ({
            ...turn,
            content: "",
            phase: undefined,
            live: undefined,
            plan: undefined,
            arguing: undefined,
            recalled: undefined,
          }));
          await new Promise((wake) => setTimeout(wake, rejoinWait(tries)));
          if (!mine()) return;
          if (stopping.current) return await cut();
          open = (signal, listen) =>
            rejoin(
              rid,
              listen.meta,
              listen.text,
              listen.phase,
              signal,
              listen.tool,
              listen.side,
              listen.recalled,
              listen.plan,
              listen.restart,
            );
        }
      } finally {
        if (flight.current === control) flight.current = null;
        if (runId.current === rid) runId.current = null;
        if (mine()) setBusy(false);
      }

      async function finish(done: Done) {
        settle();
        if (done.error === STOPPED) return cut(); // another window's Stop
        const took = (Date.now() - started) / 1000;
        write((turn) => ({
          ...turn,
          // `done.text` is the answer; the chunks were only what made the
          // wait bearable, and a provider that died after its first words
          // leaves the two disagreeing.
          content: done.text,
          skills: done.skills,
          web: done.sources,
          steps: done.steps ?? [],
          // Page links, walkthrough jumps and a proposal card, each already
          // checked on the server.
          tool_calls: done.calls,
          activities: done.activities ?? [],
          debate: done.debate ?? [],
          learned: done.learned ?? [],
          recalled: done.recalled ?? [],
          ...(done.report ? { report: done.report } : {}),
          ...(done.id ? { id: done.id } : {}),
          pending: false,
          phase: undefined,
          live: undefined,
          plan: undefined,
          arguing: undefined,
          ts: Date.now(),
          took,
          ...(done.error ? { error: done.error } : {}),
          ...(done.error && done.provider ? { by: done.provider } : {}),
          // The free chain only busy: the error counts this down and asks
          // again by itself (`Countdown`).
          ...(done.error && done.wait !== undefined ? { wait: done.wait } : {}),
        }));
        // A "yes" typed under a card settles it: the card above moves to
        // where the proposal now stands, as a press would have moved it.
        const offer = done.proposal;
        if (offer && offer.state === "pending") {
          // A trade form above answered in words: the server put it away
          // when it filed this card, so it goes here too.
          setTurns((list) =>
            list.map((turn) =>
              turn.tool_calls?.some((call) => isOpenForm(call, offer.id))
                ? {
                    ...turn,
                    tool_calls: turn.tool_calls?.map((call) =>
                      isOpenForm(call, offer.id)
                        ? { ...call, state: "cancelled" }
                        : call,
                    ),
                    activities: [],
                  }
                : turn,
            ),
          );
        }
        if (offer && offer.state !== "pending") {
          if (offer.state === "done") announceChange(offer.kind);
          setTurns((list) =>
            list.map((turn) =>
              turn.tool_calls?.some((call) => call.id === offer.id)
                ? {
                    ...turn,
                    tool_calls: settled(turn.tool_calls, offer),
                    activities: [],
                  }
                : turn,
            ),
          );
        }
        // A refused turn is never written to disk, so the thread on the
        // server is unchanged and there is nothing to re-read; a served one
        // has a new title, a new count and a spent allowance.
        if (!done.error) {
          const list = await refresh();
          const open = list.find((c) => c.active);
          if (open && mine()) setActiveId(open.id);
        } else {
          // The refusal may have just found the free models spent for the
          // day: the header says so now, not "30/30" beside it.
          const next = await readState().catch(() => null);
          if (next && mine()) setState(next);
        }
      }

      async function recover() {
        const list = await refresh().catch(() => null);
        const cid = activeRef.current ?? list?.find((c) => c.active)?.id;
        const thread = cid ? await readThread(cid).catch(() => null) : null;
        if (!mine()) return;
        const stored = thread?.messages ?? [];
        if (stored[stored.length - 1]?.role === "assistant") {
          settle();
          setTurns(stored.map((m) => ({ ...m })));
        } else fail("chat.api_error");
      }
    },
    [flush, refresh, settle, write],
  );

  // A phone that slept, or a tab left in the background, can hold a stream
  // that is dead without saying so. Back after a while, it is followed again
  // from the server's log rather than trusted (`track`).
  const hiddenAt = useRef(0);
  useEffect(() => {
    const seen = () => {
      if (document.hidden) {
        hiddenAt.current = Date.now();
        return;
      }
      const away = hiddenAt.current ? Date.now() - hiddenAt.current : 0;
      hiddenAt.current = 0;
      if (away > AWAY_MS && !stopping.current) flight.current?.abort();
    };
    document.addEventListener("visibilitychange", seen);
    return () => document.removeEventListener("visibilitychange", seen);
  }, []);

  const send = useCallback(
    async (
      text: string,
      spoken = false,
      again = false,
      deep = false,
      brief?: Brief,
      shots?: string[],
      // The question takes the place of the last exchange (`edit`).
      replace = false,
      docs?: Doc[],
      // The page's subject ("ticker:NVDA"), noted on the thread (`fresh.onTopic`).
      topic?: string,
    ) => {
      const message = text.trim();
      // A second send while one is in flight is refused, not queued: one
      // thread takes one answer at a time, and the server says 409 anyway.
      if ((!message && !again) || busy) return;
      setModel(null);
      const started = Date.now();
      // Who was supposed to answer, read before the question goes out. The
      // `meta` frame names who actually did, and the pair is the whole of
      // `chat.fallback_note` — read afterwards it would name whoever the next
      // state refresh put at the head of the chain instead.
      const chose = state?.answering ?? null;
      // Regenerating rewinds the thread server-side, so the question stays
      // where it is on screen and only the answer under it is replaced.
      setTurns((list) => [
        ...(again ? list.slice(0, -1) : list),
        ...(again
          ? []
          : [
              {
                ...blank("user", message),
                ts: started,
                spoken,
                brief,
                ...(shots?.length ? { screenshots: shots } : {}),
                ...(docs?.length ? { documents: docs } : {}),
              } as Turn,
            ]),
        { ...blank("assistant", ""), pending: true },
      ]);
      // Read when the question goes out, not when it is answered: a reader who
      // navigates while the answer is written asked about the page they were on.
      const where = { view, ...(focus ? { focus } : {}), ...(tab ? { tab } : {}) };
      const input = runInput(again ? { regenerate: true } : { message }, {
        conversation: activeId ?? undefined,
        lang,
        ...where,
        // A card is waiting: "import these" is answered with its button.
        staged_import: preview?.filename,
        ...(deep ? { depth: "deep" as const } : {}),
        ...(brief ? { brief } : {}),
        ...(topic ? { topic } : {}),
        // An edited question's pictures and documents are the server's to
        // carry over: it kept them when the first wording was filed.
        ...(shots?.length && !replace ? { screenshots: shots } : {}),
        ...(docs?.length && !replace ? { documents: docs } : {}),
        ...(replace ? { edit: true } : {}),
      });
      await track(
        input.runId,
        (signal, on) =>
          run(
            input,
            on.meta,
            on.text,
            on.phase,
            signal,
            on.tool,
            on.side,
            on.recalled,
            on.plan,
            on.restart,
          ),
        started,
        chose,
      );
    },
    [activeId, busy, focus, lang, preview, state, tab, track, view],
  );

  /**
   * Show `thread`, and follow the turn still being answered on it, if any —
   * a question asked before the reader left, picked up where it stands.
   */
  const show = useCallback(
    (thread: Thread) => {
      const stored = thread.messages.map((m) => ({ ...m }));
      const running = thread.running;
      if (!running || flight.current) {
        setTurns(stored);
        return;
      }
      setTurns([
        ...stored,
        blank("user", running.question),
        { ...blank("assistant", ""), pending: true },
      ]);
      setModel(null);
      const rid = running.run_id;
      void track(
        rid,
        (signal, on) =>
          rejoin(
            rid,
            on.meta,
            on.text,
            on.phase,
            signal,
            on.tool,
            on.side,
            on.recalled,
            on.plan,
            on.restart,
          ),
        Date.now(),
        null,
        true,
      );
    },
    [track],
  );

  // Once per mount, and keyed on nothing the read itself changes: `refresh()`
  // sets `state` halfway through, and an effect that depended on `state` was
  // torn down by its own first write — `alive` went false before the thread
  // was read, so the drawer opened on the empty state over a thread that had
  // turns in it (the guide's welcome, most visibly).
  const opened = useRef(false);
  useEffect(() => {
    if (!live || opened.current) return;
    opened.current = true;
    let alive = true;
    let done = false;
    // The state is read beside the thread, not in front of it: on a phone
    // behind a loading Home it was the slow one, and the conversation the
    // reader opened the drawer for waited on settings it does not draw.
    readState().then(
      (next) => {
        if (alive) setState(next);
      },
      () => {
        if (alive) setFailed(true);
      },
    );
    (async () => {
      try {
        const list = await readThreads();
        if (alive) setThreads(list);
        const open = list.find((c) => c.active) ?? list[0];
        // Away long enough that the question is a new one (`fresh.ts`) —
        // unless the drawer was opened onto something in particular.
        const blank =
          !held.current && (await leftLongAgo(open))
            ? await startThread().catch(() => null)
            : null;
        if (alive && blank) {
          setActiveId(blank.id);
          setTurns([]);
          setThreads(await readThreads().catch(() => list));
        } else if (alive && open) {
          setActiveId(open.id);
          const thread = await readThread(open.id);
          if (alive) show(thread);
        }
      } catch {
        if (alive) setFailed(true);
      } finally {
        // Whatever the opening read found — a thread, none, or a failure —
        // it is over, and nothing that switches threads may start before it
        // or the late answer would paint the wrong conversation over it.
        if (alive) setReady(true);
        done = true;
      }
    })();
    return () => {
      alive = false;
      // Closed (or unmounted) before the read landed: let the next open try
      // again rather than leave a drawer that never loaded.
      if (!done) opened.current = false;
    };
  }, [leftLongAgo, live, show]);

  /**
   * Answer a proposal card: run the action (as edited) or drop it.
   *
   * An AG-UI resume — the run that asked finished interrupted on this card,
   * and this one answers that interrupt. The asking turn is rewritten in place
   * on the server (its words become the receipt), so it is rewritten in place
   * here too rather than gaining a turn under it. Resolves with the refusal's
   * key when the server turned the answer down, so the card can say why and
   * stay pressable; null when it went through.
   */
  const decide = useCallback(
    async (id: string, approved: boolean, edits?: Edits): Promise<string | null> => {
      if (busy) return "chat.api_error";
      setBusy(true);
      try {
        const done = await run(
          runInput(
            {
              resume: approved
                ? {
                    interruptId: id,
                    status: "resolved",
                    payload: { approved: true, ...edits },
                  }
                : { interruptId: id, status: "cancelled" },
            },
            { conversation: activeId ?? undefined, lang },
          ),
          () => {},
          () => {},
          () => {},
        );
        if (done.error || !done.proposal) return done.error ?? "chat.api_error";
        const offer = done.proposal;
        if (offer.state === "done") announceChange(offer.kind);
        setTurns((list) =>
          list.map((turn) =>
            turn.tool_calls?.some((call) => call.id === id)
              ? {
                  ...turn,
                  content: done.text,
                  action: offer.state === "done" ? offer.kind : turn.action,
                  tool_calls: settled(turn.tool_calls, offer),
                  // The form was the proposal's; answered, there is none. A
                  // filled trade form is the card asking again, now with the
                  // planned trade's figures under it.
                  activities: offer.state === "pending" ? (done.activities ?? []) : [],
                }
              : turn,
          ),
        );
        return null;
      } catch (failure) {
        if (failure instanceof ApiError && failure.status === 409) {
          // Answered elsewhere — another window, or a typed "yes". The thread
          // on disk knows how; read it back rather than guess.
          if (activeId) {
            const thread = await readThread(activeId).catch(() => null);
            if (thread) setTurns(thread.messages.map((m) => ({ ...m })));
          }
          return null;
        }
        return "chat.api_error";
      } finally {
        setBusy(false);
      }
    },
    [activeId, busy, lang],
  );

  /**
   * Take back a ledger edit a card already made. The server reverses it
   * through the book's journal and files a line saying so; the card turns to
   * "undone" and that line lands under the thread. Resolves with the refusal's
   * key (rows changed again since, say) for the card to show; null when done.
   */
  const undo = useCallback(
    async (id: string): Promise<string | null> => {
      if (busy) return "chat.api_error";
      setBusy(true);
      try {
        const done = await undoProposal(id, lang);
        setTurns((list) => [
          ...list.map((turn) =>
            turn.tool_calls?.some((call) => call.id === id)
              ? { ...turn, tool_calls: settled(turn.tool_calls, done.proposal) }
              : turn,
          ),
          { ...blank("assistant", done.text), action: "undo_change", ts: Date.now() },
        ]);
        return null;
      } catch (failure) {
        return failure instanceof ApiError && failure.status === 409
          ? failure.detail
          : "chat.api_error";
      } finally {
        setBusy(false);
      }
    },
    [busy, lang],
  );

  /**
   * A press on a surface under turn `index` — a what-if slider let go. The
   * server's answer is appended to that surface's messages, so the surface
   * folds it in the way it folded the first ones. Resolves false when the
   * press went nowhere, for the surface to say so.
   */
  const press = useCallback(
    async (index: number, activity: string, action: A2uiAction): Promise<boolean> => {
      try {
        const more = await pressSurface(action, lang);
        setTurns((list) =>
          list.map((turn, i) =>
            i !== index
              ? turn
              : {
                  ...turn,
                  activities: turn.activities?.map((shown) =>
                    shown.id === activity
                      ? {
                          ...shown,
                          content: {
                            ...shown.content,
                            messages: [...(shown.content.messages ?? []), ...more],
                          },
                        }
                      : shown,
                  ),
                },
          ),
        );
        return true;
      } catch {
        return false;
      }
    },
    [lang],
  );

  /**
   * Cut the answer being written. Closing the stream only stops the reading
   * now, so the server is told too; the abort is what makes it immediate.
   */
  const stop = useCallback(() => {
    stopping.current = true;
    const rid = runId.current;
    if (rid) void stopRun(rid).catch(() => {});
    flight.current?.abort();
  }, []);

  /**
   * Ask the last question again, in place of the pair it left behind.
   *
   * Only ever offered on a turn the server never filed — a refusal or a stop —
   * which is what makes this honest: the thread on disk does not hold the
   * question, so asking it again replaces that turn rather than adding a
   * second copy of it under the first.
   */
  const retry = useCallback(() => {
    const answer = turns[turns.length - 1];
    const question = turns[turns.length - 2];
    if (busy || !unfiled(answer) || question?.role !== "user") return;
    setTurns((list) => list.slice(0, -2));
    void send(
      question.content,
      false,
      false,
      false,
      question.brief,
      question.screenshots,
      false,
      question.documents,
    );
  }, [busy, send, turns]);

  /**
   * Ask the refused question again, of another provider.
   *
   * The retry waits for the next render rather than following the save in
   * the same press: `send` reads who was meant to answer from the state it
   * closed over, and the old one would put a false failover note on the turn.
   */
  const switching = useRef(false);
  const retryWith = useCallback(
    async (provider: string) => {
      if (busy) return;
      try {
        const next = await saveSettings({ provider });
        switching.current = true;
        setState(next);
      } catch {
        // The refusal stays where it is, Retry and all.
      }
    },
    [busy],
  );
  useEffect(() => {
    if (!switching.current) return;
    switching.current = false;
    retry();
  }, [retry]);

  /**
   * Answer the last question again.
   *
   * Not `retry`: that one is for a question that was never answered, and it
   * re-sends it. This one has an answer on the thread, and the server rewinds
   * the pair before writing a new one — so the thread ends up holding one
   * exchange, not the same question twice.
   */
  const regenerate = useCallback(() => {
    const answer = turns[turns.length - 1];
    if (busy || !answer || answer.role !== "assistant" || answer.pending) return;
    if (answer.error || answer.stopped) return; // `retry` owns those
    void send("", false, true);
  }, [busy, send, turns]);

  /**
   * Ask the last question in other words, in place of the exchange it made.
   *
   * An answered question is on the thread, so the server takes the pair off
   * before the new wording is asked (`forwardedProps.edit`). A refused or
   * stopped one never was, and is asked like any other. Its pictures and
   * documents stay with it either way; the ticker brief does not, since the
   * words that
   * stood for it are the ones being changed.
   */
  const edit = useCallback(
    (text: string) => {
      const answer = turns[turns.length - 1];
      const question = turns[turns.length - 2];
      if (busy || !text.trim()) return;
      if (question?.role !== "user" || answer?.role !== "assistant") return;
      if (answer.action === "import") return; // a file's note, not an answer
      setTurns((list) => list.slice(0, -2));
      void send(
        text,
        false,
        false,
        false,
        undefined,
        question.screenshots,
        !unfiled(answer),
        question.documents,
      );
    },
    [busy, send, turns],
  );

  /**
   * Take the unanswered question off the thread, refusal and all — the
   * "Discard question" beside Retry.
   *
   * Local only, and correctly so: a refused or stopped turn is never written
   * (the engine saves the pair only once an answer exists), so the thread on
   * disk already holds neither and there is nothing to delete there. A failed
   * attachment is the exception to taking two: it has no question of its own
   * above it, and the user turn there belongs to an exchange that was filed.
   */
  const drop = useCallback(() => {
    if (busy) return;
    setTurns((list) => {
      const last = list[list.length - 1];
      if (!unfiled(last)) return list;
      return last?.action !== "import" && list[list.length - 2]?.role === "user"
        ? list.slice(0, -2)
        : list.slice(0, -1);
    });
  }, [busy]);

  /**
   * The reader's thumbs on `tid` changed (null: taken back). Every answer
   * keeps its own, as the server does.
   */
  const rated = useCallback((tid: string, vote: Rating | null) => {
    setTurns((list) =>
      list.map((turn) => (turn.id === tid ? { ...turn, rating: vote } : turn)),
    );
  }, []);

  /** The links `tid` went out under changed (`[]`: taken down). */
  const shared = useCallback((tid: string, links: ShareLink[]) => {
    setTurns((list) =>
      list.map((turn) => (turn.id === tid ? { ...turn, shares: links } : turn)),
    );
  }, []);

  const open = useCallback(
    async (cid: string): Promise<Opened> => {
      // Already on it, and an answer is being written into it: stay.
      if (cid === activeRef.current && flight.current) return "opened";
      const before = activeRef.current;
      detach();
      setOpening(true);
      try {
        // One this account does not hold (`chat/opening`) leaves the reader
        // on the thread they were on, and the panel says why.
        const opened = await openOrBack(cid, before, {
          activate: (id) => editThread(id, { active: true }),
          read: readThread,
          select: (id) => {
            setActiveId(id);
            setTurns([]);
          },
          show,
        });
        if (opened !== "opened") return opened;
        // A daily card's thread is not listed until somebody opens it — Home's
        // "Ask" just did — so one the list does not know is read back from the
        // server, where it is the active thread now. The header names it.
        const known = (threadsRef.current ?? []).some((c) => c.id === cid);
        if (known) {
          setThreads((list) =>
            (list ?? []).map((c) => ({ ...c, active: c.id === cid })),
          );
        } else {
          setThreads(await readThreads());
        }
        return "opened";
      } finally {
        setOpening(false);
      }
    },
    [detach, show],
  );

  const create = useCallback(async () => {
    detach();
    // Pressing New twice cannot stack blanks: the API hands back the empty
    // thread that already exists.
    const thread = await startThread();
    setActiveId(thread.id);
    setTurns([]);
    await refresh();
  }, [detach, refresh]);

  /**
   * Put the drawer on the thread a page's question on `topic` belongs to
   * (`fresh.onTopic`): stay, open the one on that subject, or start a new
   * one. Read from the server, not the list in memory: the subject of the
   * question just answered is noted there, not here.
   */
  const follow = useCallback(
    async (topic: string) => {
      const list = await readThreads().catch(() => threadsRef.current ?? []);
      const here = activeRef.current;
      const target = onTopic(list, here, topic, Date.now());
      if (target && target === here) return;
      if (target && (await open(target)) === "opened") return;
      await create();
    },
    [create, open],
  );

  /**
   * The drawer reopened on a thread left long enough ago that the question is
   * a new one: start a blank thread, as the opening read does. Not when the
   * open was for something in particular (`hold`), and not if, by the time
   * the list is read, the reader asked something or opened another thread.
   */
  const freshen = useCallback(async () => {
    const before = activeRef.current;
    const known = threadsRef.current?.find((c) => c.id === before);
    if (!ready || held.current || flight.current) return;
    if (!stale(known, lastSeen(), Date.now())) return;
    const list = await readThreads().catch(() => null);
    if (!(await leftLongAgo(list?.find((c) => c.id === before)))) return;
    if (held.current || flight.current || activeRef.current !== before) return;
    await create().catch(() => {});
  }, [create, leftLongAgo, ready]);

  // The drawer's last sighting, for `freshen` and the next opening read: when
  // it shuts, and when the app leaves the screen with it open.
  const wasLive = useRef(live);
  useEffect(() => {
    const was = wasLive.current;
    wasLive.current = live;
    if (!live) {
      held.current = false;
      if (was) markSeen();
      return;
    }
    if (!was) void freshen();
    const away = () => {
      if (document.visibilityState === "hidden") markSeen();
    };
    const gone = () => markSeen();
    document.addEventListener("visibilitychange", away);
    window.addEventListener("pagehide", gone);
    return () => {
      document.removeEventListener("visibilitychange", away);
      window.removeEventListener("pagehide", gone);
    };
  }, [live, freshen]);

  const rename = useCallback(
    async (cid: string, title: string) => {
      await editThread(cid, { title });
      await refresh();
    },
    [refresh],
  );

  const remove = useCallback(
    async (cid: string) => {
      await dropThread(cid);
      const list = await refresh();
      if (cid !== activeId) return;
      detach();
      const open = list.find((c) => c.active) ?? list[0];
      setActiveId(open?.id ?? null);
      if (open) show(await readThread(open.id));
      else setTurns([]);
    },
    [activeId, detach, refresh, show],
  );

  /**
   * Read a statement the reader just attached, and show what it would import.
   *
   * One file at a time: an attachment is a preview somebody confirms, and a
   * second one would either queue a second card behind the first or be
   * dropped with an apology. The note the server files lands on the thread,
   * so it is appended here too rather than re-read.
   */
  const attach = useCallback(
    async (file: File, mapping?: Record<string, unknown>) => {
      if (reading || busy) return;
      staged.current = file;
      const name = nameOf(file, state?.upload_types ?? []);
      setWork({ kind: "reading", filename: name });
      try {
        let content: string;
        try {
          content = await asBase64(file);
        } catch (error) {
          // A phone can hand over a file it cannot open — one still in Drive,
          // one shared out of a chat app — and the read fails before anything
          // is sent. Said as that rather than as the assistant being down, and
          // reported, since no request ever reached the server. The chat names
          // no broker: an empty platform is what tells this report apart from
          // the Import page's.
          reportUnreadable("", name, file, error);
          setTurns((list) => [
            ...list,
            about(attachFailure("chat.unreadable"), { name, blob: file, platform: "" }),
          ]);
          return;
        }
        const found = await readAttachment({
          filename: name,
          content,
          conversation: activeId ?? undefined,
          lang,
          ...(mapping ? { mapping } : {}),
        });
        // The note was filed on the thread the file was read into. A reader
        // who opened another one meanwhile finds it there, not on this one.
        const here = activeRef.current;
        if (!here || here === found.conversation) {
          if (!here && found.conversation) setActiveId(found.conversation);
          const note = about(
            { ...found.message, skills: [], web: [] },
            { name, blob: file, platform: found.platform },
          );
          setTurns((list) => [...list, note]);
        }
        // Only a file with something in it gets a card — or one whose columns
        // can still be corrected, since a mapping that read nothing is exactly
        // the one worth fixing. The note already says what happened.
        if (found.fresh.length || found.duplicates.length || found.surface?.length) {
          setPreview(found);
        } else {
          setPreview(null);
        }
        await refresh().catch(() => {});
      } catch (failure) {
        const walled = failure instanceof ApiError && failure.status === 429;
        setTurns((list) => [
          ...list,
          walled
            ? attachFailure("chat.rate_limited", failure.retryAfter)
            : about(attachFailure("chat.api_error"), {
                name,
                blob: file,
                platform: "",
              }),
        ]);
      } finally {
        setWork(null);
      }
    },
    [about, activeId, busy, lang, reading, refresh, state],
  );

  /**
   * Read the card's file again with the columns the reader corrected — the
   * mapping surface's "remap". The file never left this tab, so it is sent
   * again rather than kept anywhere on the server.
   */
  const remap = useCallback(
    (mapping: Record<string, unknown>) => {
      if (staged.current) void attach(staged.current, mapping);
    },
    [attach],
  );

  /** Write the rows on the card, plus whichever duplicates were opted in. */
  const commitImport = useCallback(
    async (broker: string, fresh: ImportRow[], duplicates: ImportRow[] = []) => {
      if (!preview || reading) return;
      // The file goes from the card once written; the note under it keeps it,
      // for the import that only looks wrong once it is in the book.
      const statement: Statement | null = staged.current
        ? { name: preview.filename, blob: staged.current, platform: preview.platform }
        : null;
      const noted = (turn: Turn) => (statement ? about(turn, statement) : turn);
      setWork({
        kind: "importing",
        filename: preview.filename,
        n: fresh.length + duplicates.length,
      });
      try {
        const done = await commitAttachment({
          filename: preview.filename,
          platform: preview.platform,
          broker,
          rows: [...fresh, ...duplicates],
          conversation: activeId ?? undefined,
          lang,
        });
        const sent = [...fresh, ...duplicates];
        const wrote = writtenRows(
          sent as unknown as PageRow[],
          (done.rejected ?? []) as unknown as PageRow[],
        ) as unknown as ImportRow[];
        const kinds = kindsOf(
          sent as unknown as PageRow[],
          (done.rejected ?? []) as unknown as PageRow[],
        );
        setReceipt({
          imported: done.imported,
          total: done.total,
          importedAt: done.imported_at,
          base: preview.base ?? null,
          money: preview.base ? moneyOf(wrote) : null,
          buys: kinds.buys,
          sells: kinds.sells,
          dividends: kinds.dividends,
        });
        setPreview(null);
        staged.current = null;
        setImported((n) => n + 1);
        setTurns((list) => [...list, noted({ ...done.message, skills: [], web: [] })]);
        await refresh().catch(() => {});
      } catch {
        setTurns((list) => [
          ...list,
          noted({
            role: "assistant",
            content: "",
            skills: [],
            web: [],
            action: "import",
            error: "chat.api_error",
            ts: Date.now(),
          }),
        ]);
      } finally {
        setWork(null);
      }
    },
    [about, activeId, lang, preview, reading, refresh],
  );

  /** Re-read one thread in place — no blank frame between the two versions. */
  const reread = useCallback(async (cid: string) => {
    const thread = await readThread(cid);
    setTurns(thread.messages.map((m) => ({ ...m })));
  }, []);

  /**
   * Open the walkthrough on its own thread.
   *
   * `auto` is the automatic open, which spends one of the account's three; one
   * the reader asked for spends nothing. The server has already made the
   * guide's thread the active one, so this only follows it there.
   */
  const guideStart = useCallback(
    async (opts: { step?: string; auto?: boolean } = {}) => {
      const next = await startGuide({ ...opts, lang });
      setGuide(next);
      if (next.thread) {
        if (next.thread !== activeRef.current) detach();
        setActiveId(next.thread);
        await reread(next.thread);
        await refresh().catch(() => {});
      }
      return next;
    },
    [detach, lang, refresh, reread],
  );

  /**
   * Catch the guide's thread up with what the account did meanwhile — an
   * import in another tab is progress, not a step to re-read. Only ever the
   * guide's own thread, and only while it is the one on screen.
   */
  const guideSync = useCallback(async () => {
    if (!guide?.active || !guide.thread || guide.thread !== activeId) return;
    const next = await syncGuide(lang);
    setGuide(next);
    if (next.changed && next.thread) await reread(next.thread);
  }, [activeId, guide, lang, reread]);

  /** Next step. Resolves with the new state, so the caller can follow it. */
  const guideAdvance = useCallback(async () => {
    const next = await advanceGuide(lang);
    setGuide(next);
    if (next.thread) await reread(next.thread);
    return next;
  }, [lang, reread]);

  const guideFinish = useCallback(async (reason: string) => {
    setGuide(await finishGuide(reason));
  }, []);

  /** Throw the card away. Nothing was written, so nothing has to be undone. */
  const discardImport = useCallback(() => {
    staged.current = null;
    setPreview(null);
  }, []);

  const settings = useCallback(async (patch: SettingsPatch) => {
    setState(await saveSettings(patch));
  }, []);

  /**
   * Take a state the caller already has.
   *
   * Storing or forgetting a key answers with the whole state, because both
   * change who serves the next turn. Handing it back here rather than
   * re-reading keeps the header, the composer's wall and the settings view
   * agreeing within the same press.
   */
  const apply = useCallback((next: ChatState) => setState(next), []);

  return {
    hold,
    leftBehind,
    state,
    threads,
    activeId,
    turns,
    busy,
    failed,
    model,
    send,
    stop,
    retry,
    retryWith,
    regenerate,
    edit,
    decide,
    undo,
    press,
    drop,
    rated,
    shared,
    open,
    create,
    follow,
    rename,
    remove,
    settings,
    apply,
    // The card belongs to the thread its note was filed on: a new or another
    // thread does not show it, and going back to that one does.
    preview:
      preview && (!preview.conversation || preview.conversation === activeId)
        ? preview
        : null,
    reading,
    work,
    opening,
    imported,
    receipt,
    ready,
    guide,
    guideStart,
    guideSync,
    guideAdvance,
    guideFinish,
    attach,
    remap,
    commitImport,
    discardImport,
    statementOf,
    /** The card's statement, read when "Report a problem" is pressed on it. */
    staged: useCallback(
      (): Statement | undefined =>
        preview && staged.current
          ? { name: preview.filename, blob: staged.current, platform: preview.platform }
          : undefined,
      [preview],
    ),
    unread,
    notice,
    dismissNotice,
  };
}
