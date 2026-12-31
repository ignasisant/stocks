/**
 * The importer's slice of `/api/v1`, and the one place that turns a file the
 * reader picked into something the API will accept.
 *
 * The file travels as base64 inside a JSON body. That is deliberate and must
 * stay that way: a cross-site HTML form can send multipart, so accepting it
 * would hand back the CSRF hole every other write here avoids by requiring
 * `application/json`. The ~33% encoding overhead is nothing against a
 * statement.
 *
 * A parser that cannot read a file answers 422, and a file over the cap
 * answers 413. Neither is a failure of the request — they are the answer, and
 * the reader has to act on them — so they come back as data rather than as a
 * thrown error the shell would render as "something went wrong". Anything else
 * is rethrown and reaches `<Loaded>` as the defect it is.
 */

import { keyHeaders } from "../../chat/sessionKey";
import { ApiError, get, send } from "../../shell/api";

/** Mirrors `MAX_BYTES` in `api/routes/import_statement/upload.py` (50 MB — why that
 *  size is explained there). Checked here so a file too big to send is refused
 *  before it is uploaded, not after. */
export const MAX_BYTES = 50 * 1024 * 1024;

export type Platform = {
  key: string;
  label: string;
  file_types: string[];
  hint: string;
  domain: string | null;
  /** The brand mark (same-origin mirror, else the brand's CDN); null for none. */
  logo: string | null;
  has_sample: boolean;
};

export type Platforms = {
  platforms: Platform[];
  /** Every extension a statement can arrive as, whichever platform is picked:
   *  the model reads first and every parser checks it, so a platform's own
   *  `file_types` is what it exports, not a limit. Optional for an older
   *  server. */
  accepts?: string[];
  /** The link to this page can be mailed to the reader (`remind`). */
  can_mail?: boolean;
};

export type Issue = {
  /** "error" | "warning". */
  severity: string;
  field: string;
  /** i18n key, e.g. `validate.oversell` — the catalog renders it. */
  key: string;
  params: Record<string, string | number>;
  /** English rendering, and only a fallback for a key the catalog lacks. */
  message: string;
};

export type Row = {
  date: string;
  ticker: string;
  action: string;
  quantity: number;
  price: number;
  currency: string;
  fee: number;
  note: string;
  /** Where the file printed it and the number it gave it: what tells two fills
   *  of one day from one read twice. Absent from an older server. */
  line?: string;
  ref?: string;
  issues: Issue[];
  duplicate: boolean;
  /** How the row has done, as a fraction in its own currency: a buy against
   *  today's quote, a sell against the FIFO cost it realized. Null for any
   *  other action or when the server could not say; absent from an older one. */
  gain?: number | null;
  /** What the row moves, in the preview's `base` at its trade date's rate: a
   *  buy's shares plus fee, a sale's proceeds less fee, a dividend. Null where
   *  no rate came; absent from an older server. */
  cash?: number | null;
  /** A buy's shares at today's quote, in `base` at today's rate. Null with no
   *  quote; absent from an older server. */
  worth?: number | null;
};

/**
 * A row the parser left out, in the parser's own shape — `{row, type, reason}`
 * and whatever fields it keeps for later (`date`, `ticker`, `amount`…).
 * `reason_key` is the catalog stem that names `reason` (`<stem>` the kind of
 * row, `<stem>_note` why), null for a reason no catalog names yet; `manual`
 * says it leaves the reader a step to take. Both optional for an older server.
 */
export type SkippedRow = Record<string, string | number | boolean | null> & {
  reason?: string;
  reason_key?: string | null;
  manual?: boolean;
};

export type Preview = {
  /** What read the file: a platform key, or `llm` for the model. Not always
   *  the one picked — that one is only tried first. */
  platform: string;
  /** The parser's display name; empty when the model read it. */
  label: string;
  /** ticker -> what the statement itself calls it. */
  names?: Record<string, string>;
  /** `trades`, `positions` (a holdings report: nothing dated to import) or
   *  `none`. */
  kind: string;
  /** The model was never reached, so only the parsers judged the file. */
  unavailable: boolean;
  filename: string;
  digest: string;
  /** Clean and warned rows. A commit writes those not flagged `duplicate`,
   *  and the duplicates too only when the reader opts them in (`written`). */
  importable: Row[];
  /** Failed validation: quarantined, never committed. */
  rejected: Row[];
  duplicates: number;
  /** Left out by the parser by design: cash, fees, tax lines. */
  skipped: SkippedRow[];
  broker: string;
  needs_broker: boolean;
  /**
   * Brokers the book already files trades under that the platform registry
   * has none for (one typed under "other" before). Optional for an older server.
   */
  brokers?: { key: string; label: string }[];
  /**
   * Importable tickers Yahoo said it does not list: they go in, but hold at
   * cost with no price until mapped. Optional for an older server.
   */
  unlisted?: string[];
  /** The prices could not be held to the market: say so before the save. */
  prices_unasked?: boolean;
  /** When the model read it: which column of the file it took for each field
   *  (`date`, `price`…). Empty when a parser read it. */
  columns?: { field: string; column: string }[];
  /** Words of the statement only the reader can explain. Optional for an
   *  older server, like the two below. */
  asks?: Ask[];
  /** How the file was read: goes back untouched with an answer, or with the
   *  commit, which is what remembers the format. */
  recipe?: Record<string, unknown> | null;
  /** Read as an earlier statement with the same columns was. */
  recalled?: boolean;
  /** Names bought here that the book does not hold yet. */
  new_positions?: string[];
  /** The reader's currency, which each row's `cash` and `worth` are in.
   *  Absent from an older server, which sends neither. */
  base?: string;
  /**
   * Tickers the model named whose fills sit far from their closes: maybe
   * another company. Their rows carry `validate.ticker_doubt`, and the reader
   * is asked (`Tickers.tsx`). Optional for an older server.
   */
  doubted?: string[];
  /** Whether saving leaves each holding where the statement says it ends;
   *  null when nothing can tell. Optional for an older server. */
  settled?: boolean | null;
  /** With `settled` false, the tickers that do not add up. */
  unsettled?: string[];
  /** Tickers the statement starts out holding and the book does not. */
  earlier?: string[];
  /** With `kind` "positions", what the report says is held, undated. Each is
   *  a buy once the reader dates it. Optional for an older server. */
  holdings?: Holding[];
  /** Companies typed by hand before, whose place this statement takes.
   *  Optional for an older server. */
  replaces?: string[];
};

/** What a word of the statement can be said to mean. */
export type Meaning = "buy" | "sell" | "dividend" | "reward" | "in" | "out" | "ignore";

/** A word nobody could read, with one of its rows to recognise it by. */
export type Ask = {
  word: string;
  rows: number;
  /** The answers that make sense for its rows, likeliest first. */
  options: Meaning[];
  date: string;
  asset: string;
  quantity: number;
};

/** What the reader adds to a second reading of the same file. */
export type Told = {
  said?: Record<string, Meaning>;
  recipe?: Preview["recipe"];
  /** Read it as new, not as an earlier statement was. */
  fresh?: boolean;
};

/** One line of a holdings report: held, never dated. */
export type Holding = {
  row: number;
  /** The symbol, else the ISIN when the file printed no symbol. */
  ticker: string;
  isin: string;
  /** The name the file printed, when the ticker was found from it. Optional
   *  for an older server. */
  name?: string;
  quantity: number;
  /** As the file named it; empty when it did not. */
  currency: string;
  /** Average paid per share when a column said so; a bare price is today's. */
  cost: number | null;
};

/** A stretch of sessions whose low-high range held the price. */
type BuyRun = {
  start: string;
  end: string;
  /** The session whose close sat nearest: the date to offer. */
  day: string;
  close: number;
  sessions: number;
};

export type BuyDates = {
  /** The Yahoo line the bars are from — what the buy is written under. */
  symbol: string;
  currency: string;
  /** The oldest session there is: a price before it cannot be dated. */
  first: string;
  /** Newest first. */
  runs: BuyRun[];
};

export type Result = {
  platform: string;
  filename: string;
  imported: number;
  /** Left out because the book already held them. Absent from an older server. */
  duplicates?: number;
  tx_ids: number[];
  broker: string;
  imported_at: string;
  /** Hand-typed positions this statement took the place of. */
  replaced?: number;
  /** Re-validated at commit time and refused — what it actually did. */
  rejected: Row[];
};

/** A committed ledger row, as `/import/last` sends the ones that survive. */
export type LedgerRow = {
  id: number | null;
  date: string;
  ticker: string;
  action: string;
  quantity: number;
  price: number;
  currency: string;
  fee: number;
  note: string;
};

export type LastImport = {
  filename: string | null;
  imported_at: string | null;
  /** The UTC day of `imported_at`: the date Profile's summary shows too. */
  imported_on?: string | null;
  platform: string | null;
  /** Rows the commit wrote. */
  rows: number;
  /** How many of them are still in the ledger — what an undo would take. */
  still_here: number;
  transactions: LedgerRow[];
  wiped: boolean;
};

/**
 * What the book holds, and how much of it was never real.
 *
 * `demo` is counted here rather than asked for, because no endpoint reports it:
 * the rule is the server's own and written down in `POST /v1/portfolio/demo` —
 * a demo row is marked by the note's first word, which is what `fees.broker_of`
 * reads. Two things on this page need it. The example statement is only offered
 * to an account with nothing real to lose, and the caption that says importing
 * removes the demo rows has to name how many.
 *
 * `complete` is whether the page saw every row. Past that many rows nothing is
 * claimed: a partial count printed as a total would be a wrong number, and a
 * book bigger than the page fetches is a book with real rows in it anyway —
 * `demo.seed` refuses a ledger that holds anything, so demo rows only ever
 * exist in a book that is nothing else.
 */
export type Book = { total: number; demo: number; complete: boolean };

/** `demo.BROKER` — the note's first word on every seeded row. */
const DEMO = "demo";

/** Whether a ledger row came from the demo book — `demo.is_demo`, same rule. */
export const isDemo = (note: string): boolean =>
  note.trim().split(/\s+/)[0]?.toLowerCase() === DEMO;

/**
 * A file staged for preview: its name, its bytes as base64, and how many.
 *
 * `surface` is which door it came through — picked from disk or pasted as text
 * — and only the anonymised import diagnostics read it: the two break
 * differently, so they are recorded apart.
 */
export type Staged = {
  filename: string;
  content: string;
  bytes: number;
  surface?: "import" | "paste";
  /** The shipped example, so the review can say these rows are not the reader's. */
  example?: boolean;
};

/**
 * Something the API refused, which the reader has to fix — not a defect.
 *
 * `unreadable` carries the parser's own reason, which is the only useful part
 * of a 422: "ClickTrade could not read this file: no header row".
 */
export type Refusal =
  | { kind: "unreadable"; detail: string }
  | { kind: "too_large" }
  | { kind: "changed" }
  | { kind: "refused"; detail: string };

function refusalOf(error: unknown): Refusal | null {
  if (!(error instanceof ApiError)) return null;
  if (error.status === 413) return { kind: "too_large" };
  if (error.status === 409) return { kind: "changed" };
  if (error.status === 422) return { kind: "unreadable", detail: error.detail };
  if (error.status === 404) return { kind: "refused", detail: error.detail };
  return null;
}

export type Outcome<T> = { ok: true; value: T } | { ok: false; refusal: Refusal };

async function attempt<T>(run: () => Promise<T>): Promise<Outcome<T>> {
  try {
    return { ok: true, value: await run() };
  } catch (error) {
    const refusal = refusalOf(error);
    if (refusal) return { ok: false, refusal };
    throw error; // a real failure — the shell draws it, with a retry
  }
}

export const listPlatforms = () => get<Platforms>("/import/platforms");

/** How many rows a page of the ledger is read for the demo count. */
const SCAN_ROWS = 200;

/** The ledger's size, and how much of it is the demo book. */
export const book = async (): Promise<Book> => {
  const page = await get<{ total: number; transactions: { note: string }[] }>(
    "/portfolio/transactions",
    { limit: SCAN_ROWS },
  );
  const demo = page.transactions.filter((row) => isDemo(row.note)).length;
  return {
    total: page.total,
    demo,
    complete: page.transactions.length >= page.total,
  };
};

/** The tickers the book holds now, from the ledger alone: no price is read. */
export const heldTickers = async (): Promise<string[]> => {
  const page = await get<{ positions: { ticker: string; shares: number }[] }>(
    "/portfolio/positions",
    { priced: "false" },
  );
  return page.positions.filter((position) => position.shares > 0).map((p) => p.ticker);
};

/**
 * Where the book stands, for the tiles above the importer.
 *
 * Off the two endpoints the Portfolio overview reads, so the figures here and
 * there cannot disagree: value and injected are `/performance` since
 * inception, the dividends `/dividends`' booked total. Two calls rather than
 * one because the dividend route also asks Yahoo for estimates, and a slow
 * answer there must not hold the value back.
 */
export type Standing = { base: string; value: number | null; injected: number | null };

export const standing = (base: string) =>
  get<Standing>("/portfolio/performance", { base });

export type Paid = { base: string; booked_total: number };

export const paid = (base: string) => get<Paid>("/portfolio/dividends", { base });

export const lastImport = () => get<LastImport>("/import/last");

/**
 * Read and validate a statement, writing nothing.
 *
 * The model reads it first and the parsers check that reading, exactly as a
 * file attached in the chat is read — so the reader's own session key rides
 * along, the one the chat would use. Without one the server's chain answers.
 *
 * `wipe` is not a write here and still belongs on the preview: with it set,
 * validation runs against an empty ledger, so nothing is flagged as a
 * duplicate of a row that is about to be deleted and no sell is rejected
 * against buys that are about to go. A preview taken without it would be a
 * preview of a different import.
 */
export const preview = (
  platform: string,
  file: Staged,
  wipe: boolean,
  told: Told = {},
) =>
  attempt(() =>
    send<Preview>(
      "POST",
      "/import/preview",
      {
        platform,
        filename: file.filename,
        content: file.content,
        surface: file.surface ?? "import",
        wipe,
        ...told,
      },
      keyHeaders(),
    ),
  );

/** A row as the server takes it back: what it says, not what was said of it. */
const plain = (row: Row) => ({
  date: row.date,
  ticker: row.ticker,
  action: row.action,
  quantity: row.quantity,
  price: row.price,
  currency: row.currency,
  fee: row.fee,
  note: row.note,
  line: row.line,
  ref: row.ref,
});

/**
 * Rows the reader corrected, read again as a statement is and writing nothing:
 * one price put right can leave the lot clean, one purchase taken out can leave
 * a later sale short. `rows` is the whole lot, not the change.
 */
export const recheck = (rows: Row[], from: Preview, wipe: boolean) =>
  attempt(() =>
    send("POST", "/import/recheck", {
      rows: rows.map(plain),
      platform: from.platform,
      filename: from.filename,
      digest: from.digest,
      wipe,
    }).then((answer) => answer as Preview),
  );

/** "I don't invest yet" ("lite") and "let me look around first" ("look") open the
 *  same smaller app; "gate" is back to bringing a portfolio in. */
export const chooseStart = (to: "gate" | "lite" | "look") =>
  send("POST", "/onboarding/start", { to });

/** Mail the signed-in reader the link to this page; false when it did not go. */
export const remind = () =>
  send("POST", "/import/reminder").then((answer) => answer.sent);

/**
 * The rows a commit writes: what the book does not hold yet, plus the rows it
 * does when the reader says they really are separate movements.
 */
export const written = (preview: Preview, keep: boolean): Row[] =>
  keep ? preview.importable : preview.importable.filter((row) => !row.duplicate);

/**
 * The rows the book already holds that the file can tell apart. They go back
 * beside the new ones and are never written: of two equal fills with one
 * booked, the other is new only by count, and alone it reads as the booked one.
 */
export const held = (preview: Preview, keep: boolean): Row[] =>
  keep
    ? []
    : preview.importable.filter((row) => row.duplicate && (row.ref || row.line));

/**
 * Write the rows the preview showed.
 *
 * The rows go back, not the file: a model's reading of the same bytes can
 * differ from one call to the next, and what is written has to be what the
 * reader looked at. The server validates them again against the ledger as it
 * is now, so its answer — not the preview's — is what actually happened.
 * `platform` is what read the file, which is what the last-import note keeps.
 * `expect` is the file's digest: how the server knows its own example statement.
 */
export const commit = (
  preview: Preview,
  file: Staged,
  broker: string,
  wipe: { on: boolean; confirm: string },
  keep = false,
) =>
  attempt(() =>
    send<Result>("POST", "/import/commit", {
      platform: preview.platform,
      filename: file.filename,
      expect: preview.digest,
      recipe: preview.recipe ?? null,
      rows: written(preview, keep).map(plain),
      held: held(preview, keep).map(plain),
      surface: file.surface ?? "import",
      // Said as well as left out of `rows`: the server validates again against
      // the book as it is now, and drops what it holds unless told not to.
      keep_duplicates: keep,
      broker,
      wipe: wipe.on,
      // The two halves travel together on purpose: a client that emptied the
      // book with `DELETE /portfolio/transactions` and then failed its commit
      // would hold an empty ledger and no undo. Here nothing is deleted until
      // the statement has parsed, validated and produced rows worth writing.
      wipe_confirm: wipe.on ? wipe.confirm : "",
    }),
  );

/**
 * The days `holding` could have been bought at `price`: one download of the
 * listing's whole history, so it is asked when the reader asks, not on arrival.
 */
export const buyDates = (holding: Holding, price: number) =>
  get<BuyDates>("/import/buy-dates", {
    ticker: holding.ticker,
    isin: holding.isin || undefined,
    currency: holding.currency || undefined,
    price,
  });

/** Delete exactly the rows the last commit inserted. */
export const undoLast = () => attempt(() => send("DELETE", "/import/last"));

/**
 * The MIME types each statement extension goes by. Android's file picker
 * filters by type, not by extension: Chrome turns `.csv` into the one type
 * Android's own table gives it, `text/comma-separated-values`, while a CSV
 * downloaded from a broker is stored as whatever the broker served — usually
 * `text/csv`. So `accept=".csv"` alone greys out the very file the reader came
 * with, and every name a CSV goes by is listed here.
 */
const MIME_TYPES: Record<string, string[]> = {
  csv: [
    "text/csv",
    "text/comma-separated-values",
    "application/csv",
    "application/vnd.ms-excel",
  ],
  pdf: ["application/pdf"],
  xlsx: ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
  xls: ["application/vnd.ms-excel"],
  ods: ["application/vnd.oasis.opendocument.spreadsheet"],
};

/** What the file input accepts: every extension, and the types it goes by. */
export function acceptOf(kinds: string[]): string {
  return kinds.flatMap((kind) => [`.${kind}`, ...(MIME_TYPES[kind] ?? [])]).join(",");
}

/**
 * The name to send for a picked file. The server reads the extension to pick
 * a parser, and a file shared out of another app can arrive named without one;
 * its type still says what it is. A name that has an extension keeps it, even
 * one nothing reads — renaming `book.xls` to `book.xls.csv` would hide it.
 */
export function nameOf(file: File, kinds: string[]): string {
  if (file.name.includes(".")) return file.name;
  const kind = kinds.find((k) => MIME_TYPES[k]?.includes(file.type));
  return kind ? `${file.name || "statement"}.${kind}` : file.name || "statement";
}

/**
 * A Blob as base64, via FileReader.
 *
 * `readAsDataURL` gives `data:<type>;base64,<payload>`, and the payload is
 * standard padded base64 with no line breaks — which is what the API's
 * `b64decode(validate=True)` insists on.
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
 * Tell the server a file could not be read, which it has no other way to hear:
 * the read above happens before any request, so a phone that hands over a file
 * it cannot open left no trace anywhere. Fire and forget — the reader is
 * already being told, and a report that fails changes nothing for them.
 */
export function reportUnreadable(
  platform: string,
  name: string,
  blob: Blob,
  error: unknown,
): void {
  // Read by shape: a FileReader throws a DOMException, which is not an Error
  // in every runtime.
  const { name: kind, message } = (error ?? {}) as {
    name?: unknown;
    message?: unknown;
  };
  send<void>(
    "POST",
    "/import/client-failure",
    {
      platform,
      filename: name.slice(0, 255),
      bytes: blob.size,
      error: (typeof kind === "string" && kind ? kind : "Error").slice(0, 64),
      message: String(message ?? error ?? "").slice(0, 500),
    },
    { touches: [] },
  ).catch(() => undefined);
}

/** What a reader did on the page that no request of its own records. The
 *  list is the server's (`UI_ACTIONS`); nothing from the statement travels,
 *  and a failure changes nothing for the reader. */
export type UiAction =
  | "override"
  | "replace"
  | "guide"
  | "guide_broker"
  | "paste"
  | "broker_asked"
  | "broker_answered"
  | "doubt"
  | "edited"
  | "wrong"
  | "discarded"
  | "typed"
  | "gate"
  | "type_open";

export function note(action: UiAction, detail = "", digest = ""): void {
  send<void>(
    "POST",
    "/import/event",
    {
      action,
      detail: detail.replace(/[^\w>:. -]/g, "").slice(0, 80),
      digest: digest.slice(0, 16),
    },
    { touches: [] },
  ).catch(() => undefined);
}

/** Delete the last-import note and nothing else — the rows stay in the book. */
export const dismissRecord = () => send("DELETE", "/import/record");

/**
 * Empty the book. Every row, not one batch — and there is no undo.
 *
 * `confirm` is the signed-in address typed back, which is what the route
 * demands: a request that destroys a ledger has to name the ledger it is
 * destroying, so no client can do this by accident.
 */
export const wipeLedger = (confirm: string) =>
  send("DELETE", "/portfolio/transactions", { confirm });

/* ------------------------------------------------------------- the repairs */

/**
 * One split the ledger never heard about, with the evidence that found it.
 *
 * Every figure is nullable because every one of them can genuinely be missing —
 * a holding Yahoo would not price has no close to divide by — and a missing
 * figure is not a zero. The proposal travels with its evidence because it is
 * only worth acting on beside it: this holding was bought at `priced_at` on
 * `priced_on`, a day whose split-adjusted close was `market_close`, and the
 * quotient of those two is a split nobody recorded.
 */
export type SplitGap = {
  ticker: string;
  /** The split's own day, YYYY-MM-DD. */
  date: string;
  /** Shares out per share in — 20 for a 20-for-1 split. */
  ratio: number;
  held_before: number | null;
  held_after: number | null;
  priced_at: number | null;
  priced_on: string;
  market_close: number | null;
  currency: string;
};

export type SplitGaps = {
  splits: SplitGap[];
  /** Yahoo was refusing this deployment: an empty list means "could not tell". */
  throttled: boolean;
};

/** One departure and one arrival that are the same shares changing custodian. */
export type Move = {
  ticker_out: string;
  /** How the receiving broker labels it — and the label that survives. */
  ticker_in: string;
  quantity: number | null;
  broker_out: string;
  broker_in: string;
  date_out: string;
  date_in: string;
  /** Per-share price the departure was booked at: the market print. */
  booked_at: number | null;
  basis_out: number | null;
  /** Per-share cost the arrival carries. That this matches `basis_out` and not
   *  `booked_at` is the whole of the evidence. */
  basis_in: number | null;
  phantom_gain: number | null;
  currency: string;
  rekey: boolean;
  out_ids: number[];
  in_id: number | null;
};

export type Moves = { moves: Move[] };

/** Price every holding against Yahoo and report the splits the book lacks. */
export const scanSplits = () => get<SplitGaps>("/import/splits/scan");

/**
 * Write the named splits, and only those.
 *
 * Named rather than "all": the scan shows its evidence one row at a time, and a
 * reader who believes one of them and not another has to be able to say so. The
 * body says *which* split and never what it is — the ratio and the row that
 * lands in the ledger come from a scan the server runs again, so a name this
 * ledger no longer misses is a 409 and nothing is written.
 */
export const applySplits = (picks: { ticker: string; date: string }[]) =>
  send("POST", "/import/splits/apply", { splits: picks });

/** One trade of a code, as the preview showed it. */
export type VenueFill = { date: string; price: number };

/** A line a code could be, priced on the day of its latest fill. */
export type VenueOption = {
  symbol: string;
  name: string;
  exchange: string;
  /** Its close on the latest fill's day; null when Yahoo could not say. */
  close: number | null;
  /** Closed near the fills on every sampled day; null when no day had a
   *  close. Only a true one can be picked. */
  agrees: boolean | null;
  /** How sure a suggestion is; null on a search the reader made. */
  confidence?: "high" | "possible" | null;
};

/**
 * The lines `query` finds on the venues of `currency`, each priced on the
 * days the code was traded. With no `query`, the companies the code and the
 * `name` the statement prints beside it suggest, those whose closes fit.
 */
export const venueOptions = (
  code: string,
  currency: string,
  fills: VenueFill[],
  query: string,
  name = "",
) =>
  send("POST", "/import/venues", {
    code,
    currency,
    fills,
    query,
    name: name.slice(0, 120),
  });

/** Whether the reader took a line offered to them or searched for it. */
export type PickSource = "suggested" | "typed";

/** The companies a holding printed by name alone could be. */
export const like = (name: string, currency: string) =>
  get("/import/like", { name: name.slice(0, 120), currency: currency || undefined });

/**
 * Price `code` as `symbol` from now on, for every account: the code map is
 * one. The server prices the line on the fills again rather than believing
 * this page, and refuses (409) a code something already prices or a line that
 * did not close near them.
 */
export const pickVenue = (
  code: string,
  currency: string,
  fills: VenueFill[],
  symbol: string,
  source: PickSource,
) =>
  send("POST", "/import/venue", {
    code,
    currency,
    fills,
    symbol,
    source,
  });

/** `doubt` when the preview asked, `reader` when the reader spoke unasked. */
export type TickerWhy = "doubt" | "reader";

/**
 * The reader's word on the ticker their rows were read under: right as it is
 * (`symbol` empty), or really `symbol`. Writes nothing: the server checks the
 * line against the fills like a venue pick (409 when it did not close near
 * them, 503 when Yahoo could not be asked) and records the answer; the rows
 * change on this page (`fixes.ts`) and travel with the commit.
 */
export const answerTicker = (
  code: string,
  currency: string,
  fills: VenueFill[],
  symbol: string,
  why: TickerWhy,
) =>
  send<{ code: string; symbol: string; answer: "kept" | "fixed" }>(
    "POST",
    "/import/ticker",
    { code, currency, fills, symbol, why },
  );

/** Departures and arrivals in this book that are one move of shares. */
export const scanMoves = () => get<Moves>("/import/moves/scan");

/**
 * Book the named moves as transfers.
 *
 * Named by the ledger ids the scan handed back, not by ticker and date: two
 * equal parcels of one security leaving the same broker on the same day differ
 * in nothing else, and accepting "one of them" under a name they share would
 * accept both.
 */
export const applyMoves = (picks: { out_ids: number[]; in_id: number | null }[]) =>
  send("POST", "/import/moves/apply", { moves: picks });

/* ------------------------------------------------------ the example statement */

/**
 * `/api/v1`, because the shell's client keeps it private and this is the one
 * call on the page that does not want JSON back.
 */
const BASE = "/api/v1";

/** The filename the response carries, which is the one the parser reads. */
export function namedBy(disposition: string | null): string | null {
  const match = /filename="?([^";]+)"?/.exec(disposition ?? "");
  return match?.[1]?.trim() || null;
}

/**
 * The shipped example statement, as the bytes a file picker would have handed
 * over.
 *
 * Deliberately not a route of its own through the app: these bytes go into the
 * same `stage -> preview -> commit -> undo` path a real upload takes, which is
 * the whole point of shipping a real statement rather than fabricating a
 * ledger. A separate "load the demo" path would be the one that drifts, and the
 * reader would learn a flow they never use again.
 *
 * `null` for every refusal, because there is nothing to say: 404 is both "this
 * platform ships no example" and "this deployment was trimmed", and the page's
 * answer to either is to not offer one. A raw `fetch` rather than the shell's
 * client only because that client parses JSON and this is a file; the cookie,
 * the origin and the base path are the same.
 */
export async function sampleStatement(
  platform: string,
): Promise<{ filename: string; blob: Blob } | null> {
  try {
    const response = await fetch(
      `${BASE}/import/sample?platform=${encodeURIComponent(platform)}`,
      { credentials: "same-origin" },
    );
    if (!response.ok) return null;
    const blob = await response.blob();
    if (blob.size === 0) return null;
    return {
      filename: namedBy(response.headers.get("Content-Disposition")) ?? "",
      blob,
    };
  } catch {
    return null;
  }
}

/** A sale an import held back for want of shares, which the book carries now. */
export type HeldSale = {
  id: number;
  date: string;
  ticker: string;
  action: string;
  quantity: number;
  price: number;
  currency: string;
  /** The statement it came from. */
  broker: string;
};

/** A statement imported before a split on a name it still shows open. */
export type ReuploadHint = {
  key: string;
  broker: string;
  ticker: string;
  split_date: string;
};

/** What looks wrong in the book and comes with its fix (`portfolio.doctor`). */
export type Finding = {
  key: string;
  kind:
    | "transfer"
    | "two_labels"
    | "oversold"
    | "duplicate"
    | "fee_in_coins"
    | "snapshot_overlap";
  ticker: string;
  ids: number[];
  detail: Record<string, unknown>;
  weight: number;
};

/** A repair the app wrote by itself; undoing its change takes it back for good. */
export type Healed = {
  kind: "fee_in_coins" | "net_dividends" | "bare_coins" | "degiro_actions";
  change_id: number;
  rows: number;
  at: string;
};

/** An open position its own fills say is priced off another instrument: read at cost. */
export type PriceMismatch = {
  ticker: string;
  /** The latest fill the price disagrees with. */
  date: string;
  /** That fill's price, as booked. */
  price: number;
  currency: string;
  /** The close on or before that day, in `currency`. */
  close: number;
};

export type Checkup = {
  held: HeldSale[];
  reupload: ReuploadHint[];
  findings: Finding[];
  healed: Healed[];
  prices: PriceMismatch[];
};

/** Everything the repairs card offers besides moves and splits. No download. */
export const checkup = () => get<Checkup>("/import/checkup");

/** Write the named held sales; a 409 when the book cannot carry them all now. */
export const applyHeld = (ids: number[]) => send("POST", "/import/held/apply", { ids });

export const dismissReupload = (key: string) =>
  send("POST", "/import/reupload/dismiss", { key });

/** Apply a finding's fix as a scan run on the server finds it; 409 once gone. */
export const applyFix = (key: string) => send("POST", "/import/fix", { key });

export const undoChange = (changeId: number) =>
  send<unknown>("DELETE", `/portfolio/changes/${changeId}`);

/**
 * Trading 212, read through its API: ask for the history, then ask again until
 * it is built. The key and secret ride in the body of each call and are kept
 * nowhere on either side; what comes back is a CSV that goes through `stage`
 * like a picked file.
 */
export const t212Request = (key: string, secret: string) =>
  send("POST", "/import/trading212/report", { key, secret }, { touches: [] });

export const t212Status = (key: string, secret: string, reportId: number) =>
  send(
    "POST",
    "/import/trading212/report/status",
    { key, secret, report_id: reportId },
    { touches: [] },
  );
