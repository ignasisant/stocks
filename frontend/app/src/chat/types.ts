/**
 * What `/api/v1/chat` says, in TypeScript.
 *
 * One file rather than a type beside each call, because the drawer's whole
 * job is holding these four shapes in agreement: the state decides what the
 * composer may offer, the thread list decides what the header says, and a
 * streamed turn has to end up looking exactly like a stored one — otherwise a
 * reload redraws the conversation differently from the way it was written.
 */

import type { Brief } from "../shell/assistant";
import type { A2uiMessage } from "./a2ui";

/** One web hit that grounded an answer. */
/** A web page, or one of the app's own documents (`step`, an in-app `url`). */
type Source = { title: string; url: string; step?: string };

/** One tool line behind an answer: what ran, on what, and what came back. */
/** `why` is the model's own words for the call, when it gave them. */
export type Step = { tool: string; arg: string; out: string; why?: string };

/** One analyst's case in the bull/bear debate an answer weighed. */
/** `failed`: that side did not arrive (an error, or past its time). */
export type DebateSide = { side: string; text: string; failed?: boolean };

/** A side of the debate while it is being argued (session-only). */
export type Arguing = DebateSide & { id: string; state: "arguing" | "done" | "failed" };

/** A tool line while the answer is still being researched: `out` once back. */
export type LiveStep = {
  id: string;
  tool: string;
  arg: string;
  out?: string;
  why?: string;
};

/** One part of a deep research's plan, as the model last ticked it. */
export type PlanStep = { text: string; done: boolean };

/**
 * A frontend tool call an answer carried — AG-UI's, as the stream handed it
 * over and as the stored turn reads it back.
 *
 * `navigate` is a button: `{ step }` a walkthrough step, `{ page, tab?,
 * ticker? }` a page. `confirm_action` is a proposal card: `{ kind, ticker,
 * args }` is what would run, and `state` whether it still waits ("pending")
 * or was answered ("done", "cancelled"). A ledger edit carries `book`
 * (`{ summary, change }`) and, taken back, reads "undone".
 */
export type ToolCall = {
  id: string;
  name: string;
  args: Record<string, unknown>;
  state?: string | null;
};

/** What a `confirm_action` proposes, and where it stands. */
export type Proposal = {
  id: string;
  kind: string;
  ticker: string;
  args: Record<string, unknown>;
  state: "pending" | "done" | "cancelled" | "undone";
  /**
   * A ledger edit (`chat/book.py`): planned on the server and committed
   * exactly as shown, so it has no form; once done, `change` is the journal
   * entry Undo takes back. `fill` is a reported trade still missing figures:
   * its form comes first, and Review turns the card into the planned trade.
   */
  book?: { summary?: string; change?: number | null; fill?: unknown };
};

/**
 * The reader's edits to a proposal before approving it: its A2UI form as
 * typed, or the symbol and arguments directly.
 */
export type Edits = {
  ticker?: string;
  args?: Record<string, unknown>;
  form?: Record<string, string>;
};

/**
 * An AG-UI activity under an answer. `type` "a2ui" is a surface the server
 * built (`chat/a2ui.tsx` draws it), and `content.messages` its A2UI messages.
 */
export type Activity = {
  id: string;
  type: string;
  content: { messages?: A2uiMessage[] } & Record<string, unknown>;
};

/**
 * One change a turn made to the saved memories (`chat/learnings.py`): what the
 * "Memory updated" line names, and what its undo puts back. `added` is undone
 * by deleting `id`; `deleted` by saving `text` again; `updated` by writing
 * `before` back over it.
 */
export type Learned = {
  op: "added" | "deleted" | "updated";
  id: string;
  text: string;
  kind: string;
  /** Learned from what the reader said, without being asked to. */
  auto?: boolean;
  /** What an update replaced. */
  before?: string;
  /** Days a question was asked on before it became a routine. */
  repeated?: number;
  /** A kept memory an added one may clash with: "Replace it" deletes it. */
  related_id?: string;
  related_text?: string;
};

/**
 * An earlier conversation quoted onto the question an answer was given, as
 * the "Based on N conversations" line lists it. `thread` opens it; `when` is
 * an ISO time.
 */
export type Recalled = { thread: string; title: string; when: string; snippet: string };

/**
 * The offer under an answer that followed the reader's "that is wrong" or "I
 * do not understand": `answer` is the id of the one they meant, `done` once
 * taken or declined.
 */
export type ReportOffer = {
  kind: "complaint" | "confusion" | "rephrase";
  answer: string;
  done?: boolean;
};

/** A thumbs on one answer. */
export type Rating = "up" | "down";

/** Why a thumbs-down, as the panel offers it (`/chat/turns/{id}/rating`). */
export type RatingReason = "made_up" | "wrong" | "missed" | "other";

/**
 * A document set beside a question, as the text the answer is written from:
 * a PDF read on the server (`POST /chat/documents`) or words pasted in one
 * piece (`name` ""). `cut` says the file held more than `text`.
 */
export type Doc = { name: string; text: string; cut: boolean };

/** One stored turn, as the API returns it. */
type Message = {
  role: string;
  content: string;
  skills: string[];
  web: Source[];
  /** The tool trace. Stored, so a reloaded answer keeps its counter. */
  steps?: Step[];
  action: string | null;
  /**
   * Set on a turn the walkthrough wrote. `step` is the registry id its card
   * presents; `state` is "done" for a receipt and "end" for the last line.
   */
  guide?: { step: string; state?: string } | null;
  /**
   * The buttons and cards under the answer: page links, walkthrough jumps and
   * proposals. Checked on the server before they are stored, and never in the
   * prose — the model's markers are scrubbed from it.
   */
  tool_calls?: ToolCall[];
  /** Surfaces drawn under the answer: a pending proposal's edit form. */
  activities?: Activity[];
  /** The bull and bear cases argued before the answer was written. */
  debate?: DebateSide[];
  /** What the turn changed in the saved memories. */
  learned?: Learned[];
  /** The earlier conversations the answer was handed. */
  recalled?: Recalled[];
  /** The offer to report the answer above, when the question said it missed. */
  report?: ReportOffer;
  /** A stored answer's id — what a thumbs names it by. None on older turns. */
  id?: string;
  /** The reader's thumbs on this answer. */
  rating?: Rating | null;
  /** When an answer written in the background (a daily card, a scheduled
   *  run) was filed. Absent on the rest. */
  at?: string;
  /** The public links the answer went out under, one per cut (`/?share=`). */
  shares?: ShareLink[];
  /** On an answer carried on from a link: that share's id. */
  shared_from?: string;
};

/** One public link to an answer: `masked` when the amounts were hidden on it. */
export type ShareLink = { id: string; masked: boolean };

/** A link the account has up, as Profile lists it (`GET /chat/shares`). */
export type ListedShare = {
  id: string;
  /** "watchlist" for a list of tickers; its `question` is its name. */
  kind: "answer" | "watchlist";
  answer_id: string;
  question: string;
  masked: boolean;
  created: string;
};

/**
 * A shared answer or list as its link shows it (`/shares/{id}`), or as it
 * would (a preview: `id` and `created` empty). Already cut on the server. A
 * list (`kind` "watchlist") has `title` and `tickers`, an empty question and
 * answer.
 */
export type SharedAnswer = SharedTurn & {
  id: string;
  kind: "answer" | "watchlist";
  title: string;
  tickers: string[];
  /** The thread's exchanges above the answer, oldest first; [] on a link
   *  made before they were kept. */
  turns: SharedTurn[];
  masked: boolean;
  /** The sharer's first name; "" on a link made before it was kept. */
  by: string;
  lang: string;
  created: string;
  /** The reader is the account that shared it. */
  mine: boolean;
};

/** One exchange of a shared thread, cut on the server. */
export type SharedTurn = {
  question: string;
  content: string;
  /** The bull and bear cases argued above the answer; [] on a link made
   *  before they were kept. */
  debate: DebateSide[];
  web: Source[];
  skills: string[];
  activities: Activity[];
};

/**
 * A turn on screen: a stored one, plus what only this session knows.
 *
 * The API stores neither a clock nor an elapsed cost (`Message` carries
 * role/content/skills/web/action and nothing else), so both are local and both
 * are absent from a thread read back from the server. A turn is drawn with
 * whatever it has rather than with a zero standing in for what was never
 * recorded.
 */
export type Turn = Message & {
  /** Epoch ms, set when this session wrote the turn. */
  ts?: number;
  /** Seconds the answer took, set when this session watched it arrive. */
  took?: number;
  /** i18n key of the refusal that replaced the answer. */
  error?: string;
  /** Seconds the refusal asks to wait — the burst wall names them. */
  wait?: number;
  /** Still being written — the stream is open. */
  pending?: boolean;
  /**
   * The research happening under a pending answer, as it happens: each tool
   * the server runs, and what it brought back once it has. Session-only and
   * dropped when the answer lands — its `steps` are the same lines, filed.
   */
  live?: LiveStep[];
  /**
   * A deep research's plan while it runs, replaced whole each time the model
   * updates it. Session-only, like `live`: the answer is what it was for.
   */
  plan?: PlanStep[];
  /**
   * The debate while it is argued: each side as it starts, speaks and ends.
   * Dropped when the answer lands, which carries the cases as `debate`.
   */
  arguing?: Arguing[];
  /**
   * What the turn is doing before it has words: `gathering`, `searching`,
   * `writing` — the key of the panel's own `chat.work_*` line.
   */
  phase?: string;
  /**
   * The reader stopped this answer before the stream ended.
   *
   * Session-only, and unlike an error it is not even a turn the server knows
   * about: aborting the request cancels the generator before the engine
   * records anything, so the thread on disk holds neither the question nor
   * the words that did arrive. What is on screen is what this session saw.
   */
  stopped?: boolean;
  /**
   * Which provider actually wrote this answer, and which one was supposed to.
   *
   * The `meta` frame names the first provider that produced a chunk, and the
   * chain's head is what `/chat/state` called `answering` when the question
   * went out. When they differ the first one answered for the second, which is
   * the only thing `chat.fallback_note` says. Both are session facts — a
   * stored turn records neither — so a reloaded thread names no provider
   * rather than naming today's.
   */
  by?: string;
  chose?: string;
  /**
   * This question was spoken, not typed.
   *
   * Session-only, like `stopped`: the thread stores the transcript and not how
   * it was dictated, so a reloaded turn is simply a question — which is what it
   * is. The badge is for the reader who is watching their own words arrive
   * through a transcription they did not proof-read.
   */
  spoken?: boolean;
  /**
   * The Ticker page's angle this question was asked with — session-only, so
   * Retry asks the same analysis again rather than its one-line label.
   */
  brief?: Brief;
  /**
   * What the screenshots pasted with this question showed, as a model read
   * them. Stored on the thread, unlike `spoken`: every later answer is still
   * reading it, so a reloaded turn can still show what was read.
   */
  screenshots?: string[];
  /**
   * The documents sent with this question: a PDF's text, a long paste. Stored
   * on the thread for the reason the screenshots are — every later answer
   * still has them to read.
   */
  documents?: Doc[];
  /**
   * An edited question that got no answer: asked again, it still takes the
   * place of the exchange above it, which the server kept.
   */
  replaces?: boolean;
};

export type Conversation = {
  id: string;
  title: string;
  title_auto: boolean;
  created: string;
  updated: string;
  messages: number;
  active: boolean;
  /** The day of a daily card's thread, "" for any other conversation. */
  daily?: string;
  /** The reader was notified of it and has not opened it since. */
  unread?: boolean;
  /** The job a scheduled run's thread came from, "" for any other. */
  scheduled?: string;
  /** What it is about, as pages name it: "ticker:NVDA", "plan"… (`fresh.onTopic`). */
  topics?: string[];
  /** An answer is still being written on it (`landed.ts` watches for it). */
  answering?: boolean;
  /** Its last question got no answer. */
  unanswered?: boolean;
  /** The reader's verdict on the thread ("good", "fine", "bad", "dismissed"), "" if never asked. */
  rated?: string;
};

/**
 * A turn on a thread that is not in its `messages`: still being answered, or
 * refused while nobody was reading. `rejoin(run_id)` replays it.
 */
type Running = {
  run_id: string;
  question: string;
  live: boolean;
  /** It takes the place of the last exchange in `messages` once answered. */
  replaces?: boolean;
};

/** The thread's last question when it got no answer: asked again or dropped. */
type Unanswered = {
  question: string;
  error: string;
  replaces?: boolean;
  screenshots?: string[];
  documents?: Doc[];
};

export type Thread = {
  id: string;
  title: string;
  messages: Message[];
  running?: Running | null;
  unanswered?: Unanswered | null;
};

export type SkillInfo = { id: string; name: string; description: string };

export type ProviderInfo = {
  id: string;
  label: string;
  models: string[];
  /** The model this account would use here: its choice, or the default. */
  model: string;
  needs_key: boolean;
  has_key: boolean;
  /** Where this provider hands out keys. Empty for a keyless one. */
  console_url: string;
  key_placeholder: string;
  /** Days before the stored key lapses, or null when none is stored. */
  key_days_left: number | null;
  /** The last four characters of the key in use here, or null. Never more. */
  key_tail?: string | null;
  /** The key in use came with the request — this tab's, not stored. */
  key_session?: boolean;
  domain: string | null;
  /** The brand's mark, same-origin where mirrored; null for the keyless chain. */
  logo?: string | null;
  /**
   * A one-click sign-in that mints the key instead of a pasted one (OAuth
   * PKCE, `connect.ts`), and where its code is traded for that key. Both or
   * neither; absent on a provider that only takes a pasted key.
   */
  connect_url?: string | null;
  connect_token_url?: string | null;
};

export type SkillsMode = "auto" | "manual" | "off";

/**
 * Everything the drawer has to know before anyone types.
 *
 * `free_left` is null — not 0 — for an account the free chain does not serve.
 * Zero is a wall that lifts tomorrow; null is an allowance that never existed,
 * and "0 of 30 left" at a reader who was never given 30 tells them they spent
 * messages they never sent. The two render differently on purpose.
 */
export type ChatState = {
  providers: ProviderInfo[];
  answering: string | null;
  /**
   * The provider the account chose, which is not always the one answering: a
   * BYOK provider picked and not yet given a key is preferred and does not
   * answer. The settings screen shows this one, or a tile would un-press
   * itself the moment it was chosen.
   */
  preferred: string | null;
  free_left: number | null;
  free_cap: number | null;
  /**
   * The free models are out for the day upstream — a wall `free_left` cannot
   * see. The header says so rather than "30/30" beside a refusal.
   */
  free_out?: boolean;
  /** What an "in depth" question takes from the free allowance. */
  deep_units: number;
  cap_reason: string | null;
  skills: SkillInfo[];
  skills_mode: string;
  skills_selected: string[];
  max_manual: number;
  /** Extensions the paperclip may offer — every parser's, plus the mapper's. */
  upload_types: string[];
  upload_max_mb: number;
  /** Whether this deployment can transcribe at all. No key, no microphone. */
  voice: boolean;
  /** Whether a pasted screenshot can be read for this account: a model that sees. */
  screenshots: boolean;
  /**
   * Whether a key can be kept on the account at all. False leaves "this tab
   * only" as the one way to use a key of your own, and the form says so
   * instead of offering a Remember box the server would refuse.
   */
  key_storage?: boolean;
  /** Saved memories ride in every prompt, and "remember that…" saves one. */
  memory?: boolean;
  /** A question that names something brings earlier conversations about it. */
  recall?: boolean;
  /** Whether this deployment serves the Claude connector (Profile → Claude). */
  connector?: boolean;
};

/**
 * One saved memory, as the memory screen lists it. `source` is where it came
 * from: a conversation that still exists ("chat", `thread` opens it), one
 * since deleted ("deleted" — the memory outlives it), or typed by hand.
 */
export type Memory = {
  id: string;
  text: string;
  kind: string;
  tickers: string[];
  source: "chat" | "deleted" | "manual";
  thread: string | null;
  thread_title: string | null;
  created: string;
  updated: string;
  /** The ISO day it stops holding; null holds for good. */
  until: string | null;
  /** Past `until`: kept on the list, out of the prompt. */
  expired: boolean;
  /** How often the reader's questions touched it, and the last day. */
  uses: number;
  last_used: string | null;
  /** What it said before it was reworded, newest last. */
  replaced: string[];
  /** Why it changed, oldest first. Older servers send none. */
  history?: MemoryChange[];
};

/**
 * Why a memory changed (`learnings.history`): restated with other figures
 * ("said"), read from a message quoted in `said` ("learned"), by hand
 * ("edited"), in place of a memory that said `was` ("replaced"), by a
 * tidy-up proposal ("review"), or by a trade that `event` the `ticker`
 * position on day `on` ("book"). `was` is the wording before.
 */
export type MemoryChange = {
  day: string;
  why: "said" | "learned" | "edited" | "replaced" | "review" | "book";
  was?: string | null;
  said?: string | null;
  reason?: string | null;
  ticker?: string | null;
  event?: "closed" | "opened" | string | null;
  on?: string | null;
};

/**
 * A change the weekly tidy-up proposes (`chat/memory_review.py`), never made
 * until the reader applies it: drop `ids`, merge them into `text`, reword
 * the one in `ids` as `text`, or retire it. A "model" reason carries the
 * model's `note`; a "book" one the trade (`ticker`, `event`, `on`).
 */
export type Suggestion = {
  sid: string;
  action: "drop" | "merge" | "reword" | "retire";
  ids: string[];
  reason: "expired" | "idle" | "same" | "model" | "book";
  text: string;
  note: string;
  ticker?: string;
  event?: "closed" | "opened" | string;
  on?: string;
};

export type Memories = {
  memories: Memory[];
  enabled: boolean;
  recall: boolean;
  max: number;
  max_chars: number;
  kinds: string[];
  /** The memory a full list offers to let go; null while there is room. */
  suggest_drop: string | null;
  suggestions: Suggestion[];
};

/** One ledger row as the preview shows it, and as the commit sends it back. */
export type ImportRow = {
  date: string;
  ticker: string;
  action: string;
  quantity: number;
  price: number;
  currency: string;
  fee: string | number;
  note: string;
  /** Why this row was flagged, rejected or held back. Empty on a clean one. */
  why: string;
  /** What the row moves and (buy or sale) is worth today, in `Preview.base`;
   *  null where no rate or quote came. Out only. */
  cash?: number | null;
  worth?: number | null;
};

/**
 * A statement read but not written.
 *
 * `fresh` is what the button commits. `duplicates` are rows the book already
 * holds — held back rather than imported with a warning, and offered by the
 * card's own checkbox for the honest repeat. `flagged` and `rejected` are both
 * about `fresh`: the first goes in with a caveat, the second does not go in.
 */
export type Preview = {
  filename: string;
  label: string;
  platform: string;
  kind: string;
  unavailable: boolean;
  broker: string;
  needs_broker: boolean;
  /** The reader's currency, which each row's `cash` and `worth` are in. */
  base?: string;
  brokers: { key: string; label: string }[];
  fresh: ImportRow[];
  duplicates: ImportRow[];
  flagged: ImportRow[];
  rejected: ImportRow[];
  skipped: { row: string; type: string; reason: string }[];
  note: string;
  message: { role: string; content: string; action: string | null };
  conversation: string | null;
  /**
   * How an export no parser owns had its columns read, as an A2UI surface
   * whose "remap" action sends a corrected mapping back. Null for a file a
   * dedicated parser read.
   */
  surface?: A2uiMessage[] | null;
};

export type Committed = {
  imported: number;
  tx_ids: number[];
  total: number;
  broker: string;
  imported_at: string;
  message: { role: string; content: string; action: string | null };
  /** Rows that no longer validated at commit: sent back, not written. */
  rejected?: ImportRow[];
};

/** The settings a client may change. Only the fields sent are applied. */
export type SettingsPatch = {
  skills_mode?: SkillsMode;
  skills?: string[];
  provider?: string;
  /** Belongs to a backend, so it travels with the provider that serves it. */
  model?: string;
  memory?: boolean;
  recall?: boolean;
};

/** Sent once a provider has actually started answering — never before. */
export type Meta = {
  provider: string;
  model: string;
  skills: string[];
  sources: Source[];
};

/**
 * How a run ended — `RUN_FINISHED`'s result, or `RUN_ERROR`'s code. Always
 * exactly one per run.
 */
export type Done = {
  text: string;
  skills: string[];
  sources: Source[];
  provider: string | null;
  error: string | null;
  steps?: Step[];
  /** The frontend tool calls the answer carried, whole. */
  calls: ToolCall[];
  /** The surfaces the run drew, by activity id — the last snapshot of each. */
  activities?: Activity[];
  /** A proposal this run asked, or one it just settled. */
  proposal?: Proposal;
  /** The cases argued before the answer. */
  debate?: DebateSide[];
  /** What the run changed in the saved memories — on a refusal too. */
  learned?: Learned[];
  /** The earlier conversations the answer was handed. */
  recalled?: Recalled[];
  /** The offer to report the answer above (`Stored.report`). */
  report?: ReportOffer;
  /** The stored answer's id, for its thumbs. Absent when nothing was stored. */
  id?: string;
  /** Seconds until the free models are awake again, on `chat.free_busy`. */
  wait?: number;
  /** The stream ended with no ending: the connection dropped, not the run. */
  lost?: boolean;
};

/**
 * A view a page's link opens the drawer on (`?chat=memory|scheduled|settings`):
 * the profile's two, and the Home start card's "AI key", which is entered in
 * the settings.
 */
export type Jump = "memory" | "scheduled" | "settings" | null;
