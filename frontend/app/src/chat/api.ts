/**
 * The drawer's half of `/api/v1/chat`, including the one route that streams.
 *
 * Everything that answers JSON goes through `shell/api` so the credentials,
 * the CSRF story (a JSON body no cross-site form can send) and the error shape
 * — `NotSignedIn`, `ApiError` — are the shell's, not a second set invented
 * here. Only `run` is local, because `get`/`send` parse the body as JSON and a
 * turn arrives as `text/event-stream` — an AG-UI event stream.
 */

import type { ResumeEntry, RunAgentInput, Tool } from "@ag-ui/core";
import { ApiError, BASE, NotSignedIn, get, retryAfter, send } from "../shell/api";
import type { Brief } from "../shell/assistant";
import type { A2uiAction, A2uiMessage } from "./a2ui";
import { keyHeaders } from "./sessionKey";
import type {
  Activity,
  Arguing,
  ChatState,
  Committed,
  Conversation,
  Doc,
  Done,
  ImportRow,
  Learned,
  ListedShare,
  LiveStep,
  Memories,
  Memory,
  Meta,
  PlanStep,
  Preview,
  Proposal,
  Rating,
  ReportOffer,
  RatingReason,
  Recalled,
  SettingsPatch,
  SharedAnswer,
  Thread,
  ToolCall,
} from "./types";

const id = (cid: string) => encodeURIComponent(cid);

/** The error a failed response stands for — `shell/api`'s, for local fetches. */
async function refusal(response: Response): Promise<never> {
  if (response.status === 401) throw new NotSignedIn();
  const detail = await response
    .json()
    .then((parsed: { detail?: string; reason?: string }) => parsed)
    .catch(() => ({}) as { detail?: string; reason?: string });
  throw new ApiError(
    response.status,
    detail.detail ?? response.statusText,
    detail.reason,
    retryAfter(response),
  );
}

/**
 * `shell/api`'s `get`/`send`, plus the tab's session-only key when it holds one.
 *
 * Only the calls whose answer depends on which key would serve go through
 * here: the state (who answers), the settings patch (it answers with the
 * state), the attachment read (the column mapper runs on the account's
 * provider) and the walkthrough's advance (its one generated line). Everything
 * else stays on the shell's helpers, so the key rides on as few requests as
 * it can.
 */
export async function keyed<T>(
  verb: "GET" | "POST" | "PATCH",
  path: string,
  body?: unknown,
): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    method: verb,
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      ...(verb === "GET" ? {} : { "Content-Type": "application/json" }),
      ...keyHeaders(),
    },
    // No GET caller passes a body; the rule only sees that `verb` may be GET.
    // oxlint-disable-next-line unicorn/no-invalid-fetch-options
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) await refusal(response);
  return (await response.json()) as T;
}

export const readState = () => keyed<ChatState>("GET", "/chat/state");

export const readThreads = () =>
  get<{ conversations: Conversation[] }>("/chat/conversations").then(
    (body) => body.conversations,
  );

export const readThread = (cid: string) =>
  get<Thread>(`/chat/conversations/${id(cid)}`);

/**
 * What a write to the chat's own state changes: the chat's answers, and no
 * screen's figures. A write that reaches the ledger (an attachment committed,
 * a proposal undone) names nothing and so forgets everything.
 */
const CHAT = { touches: ["/chat"] };

export const startThread = () => send("POST", "/chat/conversations", {}, CHAT);

export const editThread = (
  cid: string,
  body: { title?: string; active?: boolean; unread?: true; unanswered?: false },
) => send<Conversation>("PATCH", `/chat/conversations/${id(cid)}`, body, CHAT);

export const dropThread = (cid: string) =>
  send<void>("DELETE", `/chat/conversations/${id(cid)}`, undefined, CHAT);

export const saveSettings = (body: SettingsPatch) =>
  keyed<ChatState>("PATCH", "/chat/settings", body);

/**
 * Every model a provider serves, asked with the key this account would use —
 * the session's when the tab holds one, hence `keyed`. `live` is false when
 * the answer is only the curated list (no key yet, or the vendor would not say).
 */
export const readModels = (provider: string) =>
  keyed<{ provider: string; models: string[]; live: boolean }>(
    "GET",
    `/chat/models/${encodeURIComponent(provider)}`,
  );

/**
 * Read a statement attached to the thread. Writes no ledger rows.
 *
 * The file travels as base64 inside a JSON body for the reason every write
 * here does: a cross-site form can send multipart, and cannot send
 * `application/json`. The ~33% overhead is nothing against a statement.
 */
export const readAttachment = (body: {
  filename: string;
  content: string;
  conversation?: string;
  lang?: string;
  /** A corrected column mapping (the preview surface's): read with no model. */
  mapping?: Record<string, unknown>;
}) => keyed<Preview>("POST", "/chat/attachments", body);

/**
 * A picture for the question, read into words. The server stores nothing —
 * not the picture, not a turn: the reading goes back up beside the question
 * (`runInput`). `via` is the door it came in by, for the log alone.
 */
export const readScreenshot = (
  image: string,
  lang: string,
  via: "paste" | "pick" | "drop" = "paste",
) => keyed<{ text: string }>("POST", "/chat/screenshots", { image, lang, via });

/**
 * A PDF to ask about, read into the text it holds. No model, and nothing
 * stored: the text goes back up beside the question (`runInput`), as a
 * screenshot's reading does. `via` is for the log alone.
 */
export const readDocument = (
  filename: string,
  content: string,
  via: "paste" | "pick" | "drop" = "pick",
) =>
  keyed<Doc & { pages: number; read: number }>("POST", "/chat/documents", {
    filename,
    content,
    via,
  });

/**
 * What the composer did with a paste that no other request shows: the refusal
 * the reader was shown, a picture pasted where nothing can see, a thumbnail
 * taken back, a sent picture opened. The kind and a locale key, never the
 * picture or its words. Best effort, like `shell/install`'s launch: a line
 * that does not arrive is one fewer in the log.
 */
export function noteShot(
  what: "refused" | "ignored" | "removed" | "opened",
  more: { why?: string; sent?: boolean; read?: boolean } = {},
): void {
  if (typeof fetch !== "function") return;
  try {
    void fetch(`${BASE}/chat/screenshots/events`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ what, ...more }),
    }).catch(() => undefined);
  } catch {
    // A fetch that throws rather than rejects is still not the reader's problem.
  }
}

/**
 * Write the rows the preview showed.
 *
 * The rows go back up rather than the file: re-reading an export no parser
 * owns would mean a second model call, whose mapping can differ from the one
 * that was just approved on screen.
 */
export const commitAttachment = (body: {
  filename: string;
  platform: string;
  broker: string;
  rows: ImportRow[];
  conversation?: string;
  lang?: string;
}) => send<Committed>("POST", "/chat/attachments/commit", body);

/**
 * A Blob as base64, via FileReader.
 *
 * `readAsDataURL` gives `data:<type>;base64,<payload>`, and the payload is
 * padded base64 with no line breaks — what the API's `b64decode(validate=True)`
 * insists on. The Import page reads its own uploads the same way.
 */
export function asBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error ?? new Error("file could not be read"));
    reader.onload = () => {
      const url = String(reader.result);
      const comma = url.indexOf(",");
      if (comma < 0) reject(new Error("file could not be read"));
      else resolve(url.slice(comma + 1));
    };
    reader.readAsDataURL(blob);
  });
}

/**
 * Hand a provider key over to be stored, and take the new state back.
 *
 * The key travels in a JSON body and in nothing else: not in the path, not in
 * a query, not in a log line here or anywhere this module can reach. The reply
 * is the whole state, so one round trip both stores the key and says who
 * answers now — which changes, because a provider with a key of its own goes
 * to the head of the chain.
 *
 * A 503 is this deployment saying it has no encryption secret and will not
 * write a provider key in the clear. It is a refusal, not a hiccup: the caller
 * says so and does not retry.
 */
export const storeKey = (provider: string, key: string) =>
  send<ChatState>("PUT", `/chat/keys/${id(provider)}`, { key }, CHAT);

/**
 * The stored key, in full — what "Show key" reveals.
 *
 * A POST with an empty body rather than a GET: the one request any page can
 * make is a GET, and a secret has no business in a response a prefetch might
 * cache. Session only on the server (a bearer token is refused), and the
 * caller holds the answer in component state for as long as it is on screen
 * and no longer.
 */
export const revealKey = (provider: string) =>
  send<{ provider: string; key: string }>(
    "POST",
    `/chat/keys/${id(provider)}/reveal`,
    {},
    { touches: [] },
  ).then((body) => body.key);

/**
 * A press on a surface the assistant drew (A2UI's client-to-server action),
 * answered with the messages that update it — a what-if slider let go comes
 * back as its new figures. No model is asked, and nothing is stored but two
 * Saves: the plan builder's, which writes the plan (and a profile never
 * saved), and the entry checklist's, read by Review and the ticker page.
 */
export const pressSurface = (action: A2uiAction, lang?: string) =>
  send<{ messages: A2uiMessage[] }>(
    "POST",
    "/chat/actions",
    { action, lang },
    { touches: touched(action) },
  ).then((body) => body.messages);

/**
 * What a press stores, as the reads it makes stale: the plan builder's and
 * the entry checklist's Save (`chat/plan_builder.py`, `chat/entry_builder.py`).
 * Every other press stores nothing.
 */
export const touched = (action: A2uiAction): string[] =>
  action.name !== "save"
    ? []
    : action.surfaceId === "plan_builder"
      ? ["/plan", "/profile", "/review"]
      : action.surfaceId === "entry_builder"
        ? ["/plan", "/review", "/ticker"]
        : [];

/**
 * Take back a ledger edit the chat made. 409 when it is not one, or its rows
 * were changed again since — the detail is the locale key that says which.
 */
export const undoProposal = (pid: string, lang?: string) =>
  send<{ text: string; proposal: Proposal }>(
    "POST",
    `/chat/proposals/${id(pid)}/undo${lang ? `?lang=${encodeURIComponent(lang)}` : ""}`,
    {},
  );

/**
 * Thumbs on one stored answer; `vote: null` takes it back. 404 for an answer
 * the server never stored with an id (older turns, a deleted thread).
 */
export const rateTurn = (
  tid: string,
  body: { vote: Rating | null; reason?: RatingReason; note?: string; lang?: string },
) => send<{ vote: Rating | null }>("PUT", `/chat/turns/${id(tid)}/rating`, body, CHAT);

/**
 * The reader's answer to "do you want to report an error?" under the answer
 * that followed their complaint: `send` files it for the operator, false only
 * closes the offer. `tid` is the answer they meant, not the one carrying it.
 */
export const reportTurn = (
  tid: string,
  body: { send: boolean; signal: ReportOffer["kind"]; lang?: string },
) => send<{ sent: boolean }>("POST", `/chat/turns/${id(tid)}/report`, body, CHAT);

/**
 * The reader's verdict on a whole thread, or "dismissed" for the close
 * button; either way the thread is not asked again (`rated` in the list).
 */
export const rateThread = (
  cid: string,
  body: { score: "good" | "fine" | "bad" | "dismissed"; lang?: string },
) =>
  send<{ score: string }>("PUT", `/chat/conversations/${id(cid)}/rating`, body, CHAT);

/**
 * Publish an answer at `/?share=<id>`, or with `preview` see what that page
 * would hold. The same answer cut the same way is the same link.
 */
export const shareTurn = (tid: string, body: { masked: boolean; preview?: boolean }) =>
  send<SharedAnswer>("POST", `/chat/turns/${id(tid)}/share`, body, CHAT);

/** Every link this account has up, newest first; the question as the link shows it. */
export const listShares = () => get<ListedShare[]>("/chat/shares");

/** Take a link down, and every other link its answer went out under. */
export const unshare = (shareId: string) =>
  send<void>("DELETE", `/chat/shares/${id(shareId)}`, undefined, CHAT);

/** A shared answer, to anybody with the link (a guest too). 404 once taken down. */
export const readShare = (shareId: string) =>
  get<SharedAnswer>(`/shares/${id(shareId)}`);

/** A new thread that starts from a shared answer, as the reader's own. */
export const continueShare = (shareId: string) =>
  send("POST", "/chat/conversations", { from_share: shareId }, CHAT);

/** Publish a list of tickers by link, or with `preview` see what it would
 *  show. The same list under the same title is the same link. */
export const shareList = (tickers: string[], title: string, preview = false) =>
  send("POST", "/shares", { tickers, title, preview }, CHAT);

/** Put a shared list on the reader's watchlist; answers the symbols it added.
 *  Touches everything: the watchlist feeds most pages. */
export const followShare = (shareId: string) =>
  send<{ added: string[] }>("POST", `/shares/${id(shareId)}/follow`);

/** Forget the stored key. 404 when there was none, which is not an error here. */
export const forgetKey = (provider: string) =>
  send<ChatState>("DELETE", `/chat/keys/${id(provider)}`, undefined, CHAT);

// ------------------------------------------------------------ the memories

/** Everything the assistant remembers about the account, and its switches. */
export const readMemories = () => get<Memories>("/chat/memories");

/** Save one memory. 409 when the list is full: one has to go first. */
export const addMemory = (body: { text: string; kind?: string }) =>
  send("POST", "/chat/memories", body, CHAT);

export const editMemory = (
  lid: string,
  body: { text?: string; kind?: string; until?: string | null },
) => send<Memory>("PATCH", `/chat/memories/${id(lid)}`, body, CHAT);

/** Memory `lid` takes the place of `old`, which is deleted. 404 when either is gone. */
export const replaceMemory = (lid: string, old: string) =>
  send<Memory>("POST", `/chat/memories/${id(lid)}/replace`, { old }, CHAT);

/** Apply or dismiss one tidy-up proposal. 404 when it is no longer open. */
export const settleSuggestion = (sid: string, action: "apply" | "dismiss") =>
  send<{ op: string; changes: unknown[] }>(
    "POST",
    `/chat/memories/suggestions/${id(sid)}`,
    { action },
    CHAT,
  );

/** Forget one. 404 when it is already gone — an undo that removed nothing. */
export const dropMemory = (lid: string) =>
  send<void>("DELETE", `/chat/memories/${id(lid)}`, undefined, CHAT);

/** Forget every memory. Conversations are not touched. */
export const clearMemories = () => send("DELETE", "/chat/memories", undefined, CHAT);

// --------------------------------------------------------------- the stream

/**
 * The AG-UI events this drawer reads, as they arrive on the wire.
 *
 * Local rather than `@ag-ui/core`'s `AGUIEvent`: that union is keyed on a
 * TypeScript enum, and narrowing it by `type` needs the enum at runtime —
 * which is the package's zod schemas in the shell chunk every reader pays for.
 * The shapes are the protocol's; anything else the server sends is skipped.
 */
type Wire =
  | { type: "STEP_STARTED"; stepName: string }
  | { type: "CUSTOM"; name: string; value: unknown }
  | {
      type: "TEXT_MESSAGE_CONTENT";
      messageId: string;
      delta: string;
      subagentRunId?: string;
    }
  | { type: "SUBAGENT_STARTED"; subagentRunId: string; name: string }
  | { type: "SUBAGENT_FINISHED"; subagentRunId: string }
  | { type: "SUBAGENT_ERROR"; subagentRunId: string; code?: string }
  | { type: "TOOL_CALL_START"; toolCallId: string; toolCallName: string }
  | { type: "TOOL_CALL_ARGS"; toolCallId: string; delta: string }
  | { type: "TOOL_CALL_END"; toolCallId: string }
  | { type: "TOOL_CALL_RESULT"; toolCallId: string; content: string }
  | {
      type: "ACTIVITY_SNAPSHOT";
      messageId: string;
      activityType: string;
      content: Activity["content"];
    }
  | { type: "RUN_FINISHED"; result?: Partial<Done> }
  | {
      type: "RUN_ERROR";
      message: string;
      code?: string;
      metadata?: { wait?: number; provider?: string };
    };

/**
 * One SSE block's `data:` payload, or null for anything that is not an event.
 *
 * AG-UI frames carry their type inside the JSON, so there is no `event:` line
 * to read. A line opening with `:` is a comment — the server sends one
 * immediately so this reader resolves before the model has said anything.
 * `data:` may legally repeat, so the lines are joined before they are parsed,
 * even though this server never splits one (JSON never contains a raw newline).
 */
function parse(block: string): Wire | null {
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!data.length) return null;
  try {
    const event = JSON.parse(data.join("\n")) as unknown;
    return event && typeof event === "object" && "type" in event
      ? (event as Wire)
      : null;
  } catch {
    // A truncated frame is the connection dying mid-write, which the caller
    // already handles as a turn that produced no answer. Dropping it here
    // keeps one failure path instead of two.
    return null;
  }
}

/** The frontend tools this drawer runs, declared on every run. */
const TOOLS: Tool[] = [
  {
    name: "navigate",
    description: "Offer the reader a button that opens one of the app's pages.",
    parameters: {
      type: "object",
      properties: {
        page: { type: "string" },
        tab: { type: "string" },
        ticker: { type: "string" },
        step: { type: "string" },
      },
    },
  },
];

/**
 * The calls this drawer runs or answers itself. Every other tool call on the
 * stream is research the server ran — told as it happens, and filed on the
 * answer as its `steps`.
 */
const FRONTEND = new Set(["navigate", "confirm_action"]);

const ARG_KEYS = ["query", "url", "tickers", "ticker", "symbol"];

/**
 * The argument that identifies a call — the query, the URL, the tickers — as
 * the server's `_step_arg` picks it, so a live line reads exactly like the
 * trace line that replaces it when the answer lands.
 */
function stepArg(raw: string): string {
  const args = parsed(raw);
  delete args.reason; // the line's label, not its argument (`stepWhy`)
  const key = ARG_KEYS.find((name) => args[name]);
  const value = key
    ? args[key]
    : Object.keys(args)
        .sort()
        .map((name) => args[name])
        .find(Boolean);
  const text = Array.isArray(value) ? value.join(", ") : String(value ?? "");
  return text.split(/\s+/).filter(Boolean).join(" ").slice(0, 56);
}

function parsed(raw: string): Record<string, unknown> {
  try {
    const args: unknown = JSON.parse(raw || "{}");
    return args && typeof args === "object" ? (args as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/**
 * What the model said a call was for — its own words, in the reader's
 * language — cleaned as the server's `_step_why` cleans it. Empty when it
 * said nothing, and the line falls back to the tool and its argument.
 */
function stepWhy(raw: string): string {
  const said = parsed(raw).reason;
  if (typeof said !== "string") return "";
  return said
    .replace(/<[^>]*>|[<>*_`#[\]]/g, "")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ")
    .slice(0, 60)
    .trim();
}

/** What one run asks: a question, a regenerate, or an answer to a proposal. */
export type Ask =
  | { message: string; regenerate?: never; resume?: never }
  | { regenerate: true; message?: never; resume?: never }
  | { resume: ResumeEntry; message?: never; regenerate?: never };

const fresh = () =>
  globalThis.crypto?.randomUUID?.() ??
  `${Date.now()}-${Math.random().toString(36).slice(2)}`;

/**
 * The run as AG-UI's `RunAgentInput`.
 *
 * Only the new message travels: the thread on disk is the history, and the
 * server reads nothing else of `messages`. Where the reader is rides in
 * `state`; what AG-UI has no field for (the language, regenerate, an edit,
 * the staged statement, "in depth", what a pasted screenshot showed, a
 * document's text) in `forwardedProps`.
 */
export function runInput(
  ask: Ask,
  where: {
    conversation?: string;
    lang?: string;
    /** The page slug the reader is on, for the prompt's "Current view". */
    view?: string;
    /** The ticker on screen, so "is it cheap?" has an "it". */
    focus?: string;
    /** The page's open `?tab=`, so "this column" is the open tab's. */
    tab?: string;
    /** The statement a preview card is waiting on, when there is one. */
    staged_import?: string;
    /** "In depth": the research reads further (`agent.DEEP`). A question's only. */
    depth?: "deep";
    /** The Ticker page's angle on `focus`, which the server writes out. A question's only. */
    brief?: Brief;
    /** The page's subject ("ticker:NVDA"), noted on the thread. A question's only. */
    topic?: string;
    /** What the screenshots pasted with the question showed. A question's only. */
    screenshots?: string[];
    /** The documents set beside the question, as text. A question's only. */
    documents?: Doc[];
    /** The question replaces the last exchange instead of following it. */
    edit?: boolean;
  },
): RunAgentInput {
  const props: Record<string, unknown> = {};
  if (where.lang) props.lang = where.lang;
  if (ask.regenerate) props.regenerate = true;
  if (where.staged_import && ask.message !== undefined)
    props.staged_import = where.staged_import;
  if (where.depth && ask.message !== undefined) props.depth = where.depth;
  if (where.brief && ask.message !== undefined) props.brief = where.brief;
  if (where.topic && ask.message !== undefined) props.topic = where.topic;
  if (where.screenshots?.length && ask.message !== undefined)
    props.screenshots = where.screenshots;
  if (where.documents?.length && ask.message !== undefined)
    props.documents = where.documents;
  if (where.edit && ask.message !== undefined) props.edit = true;
  return {
    threadId: where.conversation ?? "",
    runId: fresh(),
    messages:
      ask.message !== undefined
        ? [{ id: fresh(), role: "user", content: ask.message }]
        : [],
    state: {
      view: where.view ?? "",
      ...(where.focus ? { focus: where.focus } : {}),
      ...(where.tab ? { tab: where.tab } : {}),
    },
    tools: TOOLS,
    context: [],
    forwardedProps: props,
    ...(ask.resume ? { resume: [ask.resume] } : {}),
  };
}

/**
 * Run the assistant, and hand the answer over as it is written.
 *
 * Resolves with how the run ended, which is authoritative: `RUN_FINISHED`'s
 * `result.text` is the finished answer and the deltas are only what made the
 * wait bearable. A stream that ends without an ending is a dropped
 * connection, and it resolves as the same refusal the server would have sent,
 * marked `lost` — the run itself goes on, on the server, and `rejoin` follows
 * it again.
 *
 * `signal` is the exception to that: an abort *throws*, because a stopped turn
 * is not a failed one and the caller keeps the words that had already arrived.
 */
export async function run(
  input: RunAgentInput,
  onMeta: (meta: Meta) => void,
  onText: (chunk: string) => void,
  onPhase: (phase: string) => void,
  signal?: AbortSignal,
  /** A piece of research starting, and again once it has come back. */
  onTool?: (line: LiveStep) => void,
  /** A side of the bull/bear debate starting, speaking, ending or failing. */
  onSide?: (side: Arguing) => void,
  /** The earlier conversations the answer was handed, before it is written. */
  onRecalled?: (recalled: Recalled[]) => void,
  /** A deep research's plan, whole, each time the model updates it. */
  onPlan?: (plan: PlanStep[]) => void,
  /** The words so far are withdrawn: the model died mid-answer, another
   * writes it again from the start. */
  onRestart?: () => void,
): Promise<Done> {
  const response = await fetch("/api/v1/chat/runs", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      // A key held for this tab only, when there is one (`sessionKey.ts`).
      ...keyHeaders(),
    },
    body: JSON.stringify(input),
    // Aborting rejects both the fetch and the reader below, so a stop takes
    // effect between two chunks rather than at the end of the answer.
    signal,
  });
  return follow(
    response,
    onMeta,
    onText,
    onPhase,
    onTool,
    onSide,
    onRecalled,
    onPlan,
    onRestart,
  );
}

/**
 * Follow run `runId` again, from its first event — `run`'s reading, for a
 * reader whose stream dropped or who comes back to a thread still being
 * answered. The server writes the answer whether anyone reads it or not, so
 * this only watches; every event is replayed, and the caller starts the turn
 * from blank. A run the server no longer holds is a 404 `ApiError`: the
 * thread on disk is then the whole answer.
 */
export async function rejoin(
  runId: string,
  onMeta: (meta: Meta) => void,
  onText: (chunk: string) => void,
  onPhase: (phase: string) => void,
  signal?: AbortSignal,
  onTool?: (line: LiveStep) => void,
  onSide?: (side: Arguing) => void,
  onRecalled?: (recalled: Recalled[]) => void,
  onPlan?: (plan: PlanStep[]) => void,
  onRestart?: () => void,
): Promise<Done> {
  const response = await fetch(`/api/v1/chat/runs/${id(runId)}`, {
    credentials: "same-origin",
    headers: { Accept: "text/event-stream" },
    signal,
  });
  return follow(
    response,
    onMeta,
    onText,
    onPhase,
    onTool,
    onSide,
    onRecalled,
    onPlan,
    onRestart,
  );
}

/**
 * Cut run `runId`. Closing the stream no longer does — the answer is written
 * on the server whether anyone reads it — so Stop has to say so.
 */
export const stopRun = (runId: string) =>
  send<void>("POST", `/chat/runs/${id(runId)}/stop`, {}, CHAT);

async function follow(
  response: Response,
  onMeta: (meta: Meta) => void,
  onText: (chunk: string) => void,
  onPhase: (phase: string) => void,
  onTool?: (line: LiveStep) => void,
  onSide?: (side: Arguing) => void,
  onRecalled?: (recalled: Recalled[]) => void,
  onPlan?: (plan: PlanStep[]) => void,
  onRestart?: () => void,
): Promise<Done> {
  if (!response.ok) await refusal(response);

  const reader = response.body?.getReader();
  if (!reader) throw new ApiError(response.status, "the response carried no body");

  const decoder = new TextDecoder();
  let buffer = "";
  let done: Done | null = null;
  // Tool calls as they are assembled: named on START, argued in pieces.
  const calls = new Map<string, { name: string; args: string }>();
  // Surfaces by activity id: a later snapshot of the same one replaces it.
  const activities = new Map<string, Activity>();
  // The debate's sides by subagent run id, as they are argued.
  const sides = new Map<string, Arguing>();
  // A memory command the run carried out before it failed: `RUN_ERROR` has
  // no result, so the change arrives ahead of it on its own.
  let learned: Learned[] | undefined;
  const side = (id: string, change: Partial<Arguing>) => {
    const was = sides.get(id);
    if (!was) return;
    const now = { ...was, ...change };
    sides.set(id, now);
    onSide?.(now);
  };
  for (;;) {
    const step = await reader.read();
    if (step.done) break;
    // CRLF is normalised on the way in so the block split below has one
    // separator to look for rather than three.
    buffer += decoder.decode(step.value, { stream: true }).replace(/\r\n/g, "\n");
    for (let cut = buffer.indexOf("\n\n"); cut >= 0; cut = buffer.indexOf("\n\n")) {
      const event = parse(buffer.slice(0, cut));
      buffer = buffer.slice(cut + 2);
      if (!event) continue;
      switch (event.type) {
        case "STEP_STARTED":
          onPhase(event.stepName);
          break;
        case "CUSTOM":
          if (event.name === "chat.meta") onMeta(event.value as Meta);
          else if (event.name === "chat.recalled")
            onRecalled?.(event.value as Recalled[]);
          else if (event.name === "chat.plan") onPlan?.(event.value as PlanStep[]);
          else if (event.name === "chat.learned") learned = event.value as Learned[];
          else if (event.name === "chat.restart") onRestart?.();
          break;
        case "TEXT_MESSAGE_CONTENT":
          // A subagent's words are its own: they never join the answer's.
          if (event.subagentRunId) {
            side(event.subagentRunId, {
              text: (sides.get(event.subagentRunId)?.text ?? "") + event.delta,
            });
          } else onText(event.delta);
          break;
        case "SUBAGENT_STARTED": {
          const fresh: Arguing = {
            id: event.subagentRunId,
            side: event.name,
            text: "",
            state: "arguing",
          };
          sides.set(fresh.id, fresh);
          onSide?.(fresh);
          break;
        }
        case "SUBAGENT_FINISHED":
          side(event.subagentRunId, { state: "done" });
          break;
        case "SUBAGENT_ERROR":
          side(event.subagentRunId, { state: "failed" });
          break;
        case "TOOL_CALL_START":
          calls.set(event.toolCallId, { name: event.toolCallName, args: "" });
          break;
        case "TOOL_CALL_ARGS": {
          const call = calls.get(event.toolCallId);
          if (call) call.args += event.delta;
          break;
        }
        case "TOOL_CALL_END": {
          const call = calls.get(event.toolCallId);
          if (call && !FRONTEND.has(call.name)) {
            onTool?.({
              id: event.toolCallId,
              tool: call.name,
              arg: stepArg(call.args),
              ...(stepWhy(call.args) ? { why: stepWhy(call.args) } : {}),
            });
          }
          break;
        }
        case "TOOL_CALL_RESULT": {
          const call = calls.get(event.toolCallId);
          if (call && !FRONTEND.has(call.name)) {
            onTool?.({
              id: event.toolCallId,
              tool: call.name,
              arg: stepArg(call.args),
              ...(stepWhy(call.args) ? { why: stepWhy(call.args) } : {}),
              out: String(event.content),
            });
          }
          break;
        }
        case "ACTIVITY_SNAPSHOT":
          activities.set(event.messageId, {
            id: event.messageId,
            type: event.activityType,
            content: event.content,
          });
          break;
        case "RUN_FINISHED":
          done = {
            text: "",
            skills: [],
            sources: [],
            provider: null,
            ...event.result,
            error: null,
            calls: assemble(calls, event.result?.proposal?.id),
            activities: [...activities.values()],
          };
          break;
        case "RUN_ERROR":
          done = {
            ...FAILED,
            error: event.code ?? "chat.api_error",
            ...(learned ? { learned } : {}),
            ...(typeof event.metadata?.wait === "number"
              ? { wait: event.metadata.wait }
              : {}),
            // "Gemini is overloaded": the reader's own key, named by the
            // refusal, not the provider the turn was first sent to.
            ...(event.metadata?.provider ? { provider: event.metadata.provider } : {}),
          };
          break;
      }
    }
  }
  // No ending: the connection dropped, not the run, which the server goes on
  // answering — `lost` is what tells the caller to `rejoin` it.
  return done ?? { ...FAILED, lost: true };
}

const FAILED: Done = {
  text: "",
  skills: [],
  sources: [],
  provider: null,
  error: "chat.api_error",
  calls: [],
};

/**
 * The finished calls. Arguments are only acted on once whole (AG-UI's rule),
 * and one whose arguments do not parse is dropped rather than half-drawn. The
 * proposal's call starts out pending: that is what the run stopped on.
 */
function assemble(
  calls: Map<string, { name: string; args: string }>,
  asking?: string,
): ToolCall[] {
  const out: ToolCall[] = [];
  for (const [id, call] of calls) {
    if (!FRONTEND.has(call.name)) continue;
    try {
      const args = JSON.parse(call.args || "{}") as Record<string, unknown>;
      out.push({
        id,
        name: call.name,
        args,
        ...(id === asking ? { state: "pending" } : {}),
      });
    } catch {
      continue;
    }
  }
  return out;
}
